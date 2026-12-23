"""单实例告警对话。只保存范围、轮号、方向及短期核对摘要，不缓存问题、证据或日志原文。"""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import json
from threading import BoundedSemaphore, Event, Lock
import time
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import ai_policy, assistant, offline, sites, command_model, model_analysis, runtime_reads
from .management import DB
from .security import audit, db_session, fail, stamp, utc

router = APIRouter(prefix="/api/v1/ai/conversations")
session = contextmanager(db_session)


class Turn(assistant.Ask):
    aid: int = Field(strict=True, gt=0, le=2**63-1)
    turn: int = Field(strict=True, ge=1, le=1000)


@dataclass
class Conversation:
    owner: tuple
    scope: tuple
    touched: float
    number: int = 0
    focus: tuple[str, bool] | None = None
    active: Event | None = None
    ticket: str | None = None
    analyzing: bool = False
    offer: tuple[tuple[str,...],float] | None = None
    past: tuple[str,...] = ()  # 仅保留已完成模型分析的问答摘要，用于核对可选的前文



_lock = Lock()
_workers = BoundedSemaphore(2)  # 三连接池为监控、取消和撤权留出余量。
_rooms: dict[UUID, Conversation] = {}


def start(cid, user, data):
    """仅在短锁内分配轮次。重复提交、并行同会话与替换主机均拒绝。"""
    now = time.monotonic()
    owner = (user.id, user.sid)
    scope = (data.aid, data.host_id, data.revision)
    with _lock:
        for key, value in list(_rooms.items()):
            if not value.active and now-value.touched > 900:
                del _rooms[key]
        room = _rooms.get(cid)
        if room and (room.owner != owner or room.scope != scope):
            fail(404, "not_found")
        if data.turn != (room.number if room else 0)+1:
            fail(409, "stale_turn")
        if not room and (len(_rooms) >= 256 or sum(r.owner == owner for r in _rooms.values()) >= 12):
            fail(429, "conversation_limit")
        active = [r for r in _rooms.values() if r.active]
        if len(active) >= 8 or any(r.owner == owner for r in active):
            fail(429, "conversation_busy")
        room = room or Conversation(owner, scope, now)
        _rooms[cid] = room
        room.offer = None
        room.number = data.turn
        room.active = Event()
        return room, room.active


def allowed(db, user, data):
    policy = ai_policy.load()
    return (policy.settings.enabled and policy.revision == data.revision
            and assistant.authorize(db, user, data.aid, data.host_id))


@router.delete("/{cid}", status_code=204)
def close(cid: UUID, user: sites.User, request: Request, db: DB):
    with _lock:
        room = _rooms.get(cid)
        if room and room.owner == (user.id, user.sid):
            if room.active:
                room.active.set()
            del _rooms[cid]
        else:
            return Response(status_code=204)
    if room.ticket:
        ai_policy.claim(room.ticket, user, consume=True)
    audit(db, request, "ai.close", user.id)
    db.commit()
    return Response(status_code=204)


@router.post("/{cid}/turns/{number}/cancel", status_code=204)
def cancel(cid: UUID, number: sites.Number, user: sites.User, request: Request, db: DB):
    with _lock:
        room = _rooms.get(cid)
        if not room or room.owner != (user.id, user.sid) or room.number != number:
            fail(404, "not_found")
        if room.active and not room.analyzing:
            room.active.set()
    audit(db, request, "ai.cancel", user.id)
    db.commit()
    return Response(status_code=204)


def produce(request, user, data, focus, stop, send):
    # 工作线程独享数据库会话。队列只含有界的步骤和一份报告，慢客户端不阻塞事务。
    def progress(event, tool, state):
        if stop.is_set():
            raise InterruptedError()
        send(event, dict(tool=tool, state=state))

    if not _workers.acquire(False):
        send("error", {"code":"busy"})
        return
    try:
        with session() as db:
            if stop.is_set():
                return
            model = runtime_reads.command_provider(request,user)
            projection = {} if model and model.diagnosis and not data.route_text else None
            answer = assistant.diagnose(data.aid, data, request, db, user, progress, focus, projection)
            if projection:
                answer["analysis"] = model_analysis.preview(data.question,answer,projection,model)
        if stop.is_set():
            if answer["ticket"]:
                ai_policy.claim(answer["ticket"], user, consume=True)
            return
        send("report", answer)
    except Exception:
        send("error", {"code":"diagnosis_failed"})
    finally:
        _workers.release()
        if stop.is_set():
            send("cancelled", {})


def recheck(user, data):
    with session() as db:
        return bool(allowed(db, user, data))


@router.post("/{cid}/turns")
def turns(cid: UUID, data: Turn, request: Request, db: DB, user: sites.User):
    if not data.question.strip() or request.query_params:
        fail(422, "invalid_parameters")
    if not allowed(db, user, data):
        fail(403, "diagnosis_disabled")
    db.commit()
    room, stop = start(cid, user, data)
    if room.ticket:
        ai_policy.claim(room.ticket, user, consume=True)
        room.ticket = None
    identity = dict(conversation=str(cid), turn=data.turn, host_id=str(data.host_id), aid=data.aid)

    def frame(event, payload):
        body = json.dumps(dict(identity, payload=payload), ensure_ascii=False, allow_nan=False)
        return f"event: {event}\ndata: {body}\n\n"

    async def stream():
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        def send(event, value):
            if event == "report":
                room.ticket = value["ticket"]
            loop.call_soon_threadsafe(queue.put_nowait, (event, value))

        worker = asyncio.create_task(asyncio.to_thread(produce, request, user, data, room.focus, stop, send))
        answer = None
        completed = False
        try:
            async with asyncio.timeout(12):
                while not stop.is_set():
                    event, value = await queue.get()
                    if stop.is_set():
                        return
                    if event == "error":
                        yield frame(event, value)
                        return
                    if event != "report":
                        yield frame(event, value)
                        continue
                    answer = value
                    if not await asyncio.to_thread(recheck, user, data):
                        raise PermissionError()
                    report = answer["report"]
                    for fact in report["facts"]:
                        if not await asyncio.to_thread(recheck, user, data):
                            raise PermissionError()
                        if stop.is_set():
                            return
                        yield frame("delta", dict(section="facts",text=fact["text"],ref=fact["ref"]))
                    for section in ("possible", "unknown", "actions"):
                        for text in report[section]:
                            if stop.is_set():
                                return
                            yield frame("delta", dict(section=section, text=text))
                    if not await asyncio.to_thread(recheck, user, data):
                        raise PermissionError()
                    if stop.is_set():
                        return
                    yield frame("report", dict(answer, generated_at=stamp(utc())))
                    with _lock:
                        if stop.is_set():
                            return
                        room.focus = offline.direction(data.question, room.focus)
                        if answer.get("analysis"):
                            view = answer["analysis"]
                            hashes = tuple(ai_policy.digest(b) for b in (view["brief"],view["with_metrics"]) if b)
                            room.offer = (hashes,time.monotonic()+120)
                        completed = True
                    yield frame("done", {})
                    return
        except Exception:
            if not stop.is_set():
                yield frame("error", {"code":"stream_failed"})
        finally:
            stop.set()
            if not completed and room.ticket:
                await asyncio.to_thread(ai_policy.claim, room.ticket, user, consume=True)

    class ScopedStream(StreamingResponse):
        # 即使响应头阶段已断开、生成器未进入，也归还会话名额。
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                stop.set()
                with _lock:
                    room.active = None
                    room.touched = time.monotonic()

    return ScopedStream(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering":"no"})


@router.post("/{cid}/turns/{number}/analysis/cancel",status_code=204)
def cancel_analysis(cid: UUID,number: sites.Number,user: sites.User,request: Request,db: DB):
    # 取消可先于 POST 抵达。销毁尚未消费的预览，不停止同一轮的本地取证。
    with _lock:
        room = _rooms.get(cid)
        if not room or room.number!=number or room.owner!=(user.id,user.sid):
            fail(404,"not_found")
        room.offer = None
        if room.analyzing and room.active:
            room.active.set()
    audit(db,request,"ai.analysis.cancel",user.id)
    db.commit()
    return Response(status_code=204)


@router.post("/{cid}/turns/{number}/analysis")
def analysis(cid: UUID, number: sites.Number, data: model_analysis.RequestData, request: Request,
             db: runtime_reads.CreationDB, user: runtime_reads.Creator):
    """独立的逐次授权。重放、换轮次、修改摘要或添加未授权历史均不能占用额度。"""
    model = runtime_reads.command_provider(request,user)
    if (not model or not model.diagnosis or not data.consent or request.query_params):
        fail(403,"model_denied")
    try:
        raw = model_analysis.payload(data)
    except (ValueError,UnicodeError):
        fail(422,"invalid_parameters")
    digest = ai_policy.digest(data.brief.model_dump())
    history = tuple(ai_policy.digest(q.model_dump()) for q in data.history)
    stop = Event()
    with _lock:
        room = _rooms.get(cid)
        if (not room or room.owner!=(user.id,user.sid)
                or room.scope!=(data.aid,data.host_id,data.revision)):
            fail(404,"not_found")
        if (room.number!=number or room.active or not room.offer or digest not in room.offer[0]
                or room.offer[1]<=time.monotonic() or (history and history!=room.past)):
            fail(409,"stale_preview")
        if any(r.owner==room.owner and r.active for r in _rooms.values()) or not model.operation.acquire(False):
            fail(429,"model_busy")
        expires = room.offer[1]
        room.analyzing = True
        room.active = stop

    def release():
        with _lock:
            room.active = None
            room.analyzing = False
            room.touched = time.monotonic()
        model.operation.release()

    try:
        command_model.lock_quota(db,request,user,model)
        bound = allowed(db,user,data)
        if not bound or stop.is_set():
            fail(403,"diagnosis_disabled")
        remaining = command_model.reserve(db,request,user,model,bound.host,"analysis",data)
        room.offer = None
    except BaseException:
        release()
        raise

    def frame(event,value):
        body = json.dumps(dict(conversation=str(cid),turn=number,aid=data.aid,
                               host_id=str(data.host_id),payload=value),ensure_ascii=False)
        return f"event: {event}\ndata: {body}\n\n"

    def check(result=None):
        with session() as current:
            if (stop.is_set() or runtime_reads.command_provider(request,user) is not model
                    or allowed(current,user,data)!=bound):
                raise PermissionError
            if result:
                audit(current,request,"ai.analysis",user.id,bound.host,result)
                current.commit()

    async def before_send():
        await asyncio.to_thread(check)
        if stop.is_set() or time.monotonic()>=expires:
            raise PermissionError

    async def stream():
        from contextlib import aclosing
        try:
            async with asyncio.timeout(34):
                await asyncio.to_thread(check)
                if stop.is_set():
                    return
                async with aclosing(model_analysis.generate(model,raw,len(data.brief.evidence),stop,before_send)) as events:
                    async for event,value in events:
                        last = event=="report"
                        usage = f"{value['prompt']}/{value['completion']}" if last else None
                        await asyncio.to_thread(check,usage)
                        if stop.is_set():
                            return
                        if last:
                            value["remaining"] = remaining
                            value["context"] = model_analysis.context(data.brief.question,value["text"])
                        yield frame(event,value)
                if not stop.is_set():
                    room.past = (*history,ai_policy.digest(value["context"]))[-2:]
                    yield frame("done",{})
        except Exception:
            if not stop.is_set():
                yield frame("error",dict(code="analysis_failed"))

    class AnalysisStream(StreamingResponse):
        async def __call__(self,scope,receive,send):
            try:
                await super().__call__(scope,receive,send)
            finally:
                stop.set()
                release()

    return AnalysisStream(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})
