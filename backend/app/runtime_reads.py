"""共享只读任务。路由指定类型，领取、回传和用户读回都必须匹配同一类型与绑定。"""
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import json
from threading import Lock
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError

from . import command_model, containers, log_search, local_speech
from .database import PRIVATE, app_engine, verify_instance
from .log_reads import Agent, DB, User, naive
from .runtime_contracts import ProcessResult, ServiceResult, RuntimeSources, PsQuery, PsResult, SystemResult
from .security import audit, new_id, one, reject, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")
CONFIG = PRIVATE / "runtime-sources.json"
CONTAINERS = "containers.list"
PROCESSES = "processes.list"
SERVICES = "services.status"
LOGS = "logs.search"
PS = "commands.ps.v1"
TOPICS = {CONTAINERS:"containers", PROCESSES:"processes", SERVICES:"services", LOGS:"logs", PS:"ps"}
COMMANDS = {PS:"/usr/bin/ps -ef", "commands.df.v1":"/usr/bin/df -h", "commands.free.v1":"/usr/bin/free -h",
            "commands.ss.v1":"/usr/bin/ss -tuln", "commands.uptime.v1":"/usr/bin/uptime"}
TOPICS.update({kind:kind.split(".")[1] for kind in COMMANDS})
INTENTS = {phrase:kind for kind, phrases in (
    (PS,("列出所有进程","查看所有进程")),
    ("commands.df.v1",("查看磁盘使用情况","查看磁盘空间","磁盘呢","磁盘还剩多少空间","还有多少可用磁盘空间")),
    ("commands.free.v1",("查看内存使用情况","查看内存","内存呢","还有多少可用内存","可用内存还有多少","内存还剩多少","查看可用内存","内存还剩多少可用","剩余内存是多少")),
    ("commands.ss.v1",("查看网络监听端口","查看监听端口","端口呢")),
    ("commands.uptime.v1",("查看系统运行时间","系统运行多久了","运行时间呢"))
) for phrase in phrases}


def creation_session():
    # 在会话锁后用最新已提交的记录统计跨主机名额。绑定到 Engine 的选项在
    # session_user 更新活跃时间并提交后仍有效，不改变其他接口或连接池默认隔离级别。
    with Session(app_engine().execution_options(isolation_level="READ COMMITTED")) as db:
        verify_instance(db.connection())
        yield db


CreationDB = Annotated[Session, Depends(creation_session)]


def creation_user(request: Request, db: CreationDB):
    return session_user(request,db)


Creator = Annotated[object, Depends(creation_user)]


# 单实例、有限容量。只缓存已验证字段；实例重启或提前淘汰时客户端重新查询。
_cache = {}
_searches = {}
_lock = Lock()


def purge():
    with _lock:
        for store in (_cache,_searches):
            for key in list(store):
                if store[key][0] <= time.monotonic():
                    del store[key]


def cached(store,key):
    with _lock:
        expires,value=store.get(key,(0,None))
        return value if expires>time.monotonic() else None


def authorize(db, host, uid, sid, kind, search=None):
    if kind==LOGS:
        if not search:
            return None
        source=log_search.sources(host).get(search["source"])
        if source and uid in source.readers:
            row=binding(db,host,uid,sid,source.agent_id)
            if row:
                canonical=json.dumps(search,sort_keys=True,separators=(",",":"))
                digest=hashlib.sha256((source.model_dump_json()+canonical).encode()).hexdigest()
                # 上一页边界只用于平台复核，不交给读取器。
                params={**source.public(),**search}
                boundary=params.pop("_boundary",None)
                return dict(row,params=params,scope=digest,boundary=boundary,
                            registration=source.model_dump_json())
        return None
    try:
        path = containers.CONFIG if kind == CONTAINERS else CONFIG
        if path.stat().st_size > 131072:
            return None
        if kind == CONTAINERS:
            sources = containers.Sources.model_validate_json(path.read_bytes()).sources
        else:
            cfg = RuntimeSources.model_validate_json(path.read_bytes())
            sources = {PS:cfg.ps_readers, PROCESSES:cfg.processes, SERVICES:cfg.services}.get(kind, [])
            if kind in COMMANDS and kind != PS:
                sources = [s for s in cfg.command_readers if s.operation == kind]
        source, = [s for s in sources if str(s.host_id) == host]
    except (OSError, ValueError):
        return None
    if uid not in source.readers:
        return None
    if kind in COMMANDS:
        row = binding(db,host,uid,sid,source.agent_id)
        if row and row["role"] in ("admin","operator"):
            return dict(row,params={"operation":kind},scope=hashlib.sha256(source.model_dump_json().encode()).hexdigest())
        return None
    if len(set(source.ids)) != len(source.ids):
        return None
    row=binding(db,host,uid,sid,source.agent_id)
    if row:
        return dict(row,params={"ids":source.ids},scope=hashlib.sha256(source.model_dump_json().encode()).hexdigest())


def binding(db,host,uid,sid,agent_id):
    now = utc()
    return one(db, """SELECT a.id agent,h.id host,u.role FROM hosts h
        JOIN agents a ON h.active_agent_id=a.id AND a.host_id=h.id
        JOIN agent_credentials c ON c.agent_id=a.id
        JOIN sessions s ON s.id=:sid JOIN users u ON s.user_id=u.id
        LEFT JOIN host_grants g ON g.user_id=u.id AND g.host_id=h.id
        WHERE h.public_id=:host AND a.public_id=:agent AND u.id=:uid
        AND h.archived_at IS NULL AND a.revoked_at IS NULL AND c.revoked_at IS NULL
        AND c.expires_at>:now AND s.revoked_at IS NULL AND u.disabled_at IS NULL
        AND s.expires_at>:now AND s.touched_at>:cutoff
        AND (u.role='admin' OR (u.role IN ('viewer','operator') AND g.enabled=1)) FOR SHARE""",
        host=host, agent=str(agent_id), uid=uid, sid=sid, now=now, cutoff=now-timedelta(minutes=30))


def valid(db, job):
    search=cached(_searches,job.id) if job.kind==LOGS else None
    scope = authorize(db, job.public_id, job.user_id, job.session_id, job.kind, search)
    if scope and job.agent_id == scope["agent"] and scope["scope"] == job.scope:
        return scope


def lock_binding(db, host):
    # 先取得绑定，再锁会话和任务。与 Agent 领取/回传保持一致，避免轮询与建单反向等待。
    one(db, """SELECT id FROM agents WHERE id=(SELECT active_agent_id FROM hosts
        WHERE public_id=:host) FOR UPDATE""", host=str(host))


def locked(db, rid, kind):
    return one(db, """SELECT r.*,h.public_id FROM runtime_reads r JOIN hosts h ON h.id=r.host_id
        WHERE r.id=:rid AND r.kind=:kind FOR UPDATE""", rid=str(rid),kind=kind)


def finish(db, job, state):
    db.execute(text("""UPDATE runtime_reads SET state=:state,completed_at=:now
        WHERE id=:id AND state IN ('queued','running')"""),dict(state=state,now=utc(),id=job.id))


def current(db, job):
    if job.state not in ("queued","running"):
        return job.state
    if job.deadline <= utc():
        state = "expired"
    elif job.claims >= (1 if job.kind in COMMANDS else 2) and job.until_at <= utc():
        state = "failed"
    else:
        return job.state
    finish(db, job, state)
    return state


def create(host_id, request, db, user, kind, query=None):
    lock_binding(db, host_id)
    if kind in COMMANDS:
        # 管理操作先锁账号再锁绑定。这里已持有绑定，禁止反向等待管理事务。
        try:
            one(db,"SELECT id FROM users WHERE id=:id FOR UPDATE NOWAIT",id=user.id)
        except OperationalError as exc:
            if exc.orig.args[0] != 3572:
                raise
            db.rollback()
            verify_instance(db.connection())
            reject(db,request,429,"read_busy",user.id)
    one(db,"SELECT id FROM sessions WHERE id=:id FOR UPDATE", id=user.sid)
    search=None
    prior_scope=None
    if kind==LOGS:
        if isinstance(query,log_search.Next):
            prior=locked(db,query.after,LOGS)
            if not prior or prior.public_id!=str(host_id) or prior.session_id!=user.sid or prior.user_id!=user.id:
                reject(db,request,404,"unknown_read",user.id)
            content=cached(_cache,(prior.id,prior.digest))
            previous=cached(_searches,prior.id)
            if prior.state!="succeeded" or not content or not content["cursor"] or not previous:
                reject(db,request,409,"log_page_expired",user.id)
            prior_scope=valid(db,prior)
            if not prior_scope:
                reject(db,request,403,"log_denied",user.id)
            last=content["items"][-1]
            search=dict(previous,cursor=content["cursor"],_boundary=[last["at"],last["position"]])
        else:
            search=dict(query.model_dump(mode="json"),cursor=None)
    scope = authorize(db, str(host_id), user.id, user.sid, kind, search)
    if not scope or (prior_scope and prior_scope["registration"]!=scope["registration"]):
        reject(db, request, 403, "container_denied" if kind == CONTAINERS else "runtime_denied", user.id)
    now = utc()
    # 只锁本绑定下的候选，避免持有会话锁时等待其他主机的回传事务。
    row = one(db, """SELECT id,deadline FROM runtime_reads WHERE session_id=:sid
        AND agent_id=:aid AND kind=:kind AND scope=:scope AND deadline>:now AND state IN ('queued','running')
        LIMIT 1 FOR UPDATE""",sid=user.sid,kind=kind,aid=scope["agent"],scope=scope["scope"],now=now)
    if row:
        return dict(read_id=row.id,expires_at=stamp(row.deadline))
    if kind in COMMANDS:
        # 绑定锁串行同主机，用户锁串行跨会话建单。任一维度最多一项在途、每分钟六次。
        counts = one(db, """SELECT COUNT(*) n,
            SUM(state IN ('queued','running') AND deadline>:now) active FROM runtime_reads
            WHERE kind LIKE 'commands.%' AND created_at>:cutoff AND (user_id=:uid OR host_id=:host)""",
            now=now,uid=user.id,host=scope["host"],cutoff=now-timedelta(minutes=1))
        if counts["n"] >= 6 or counts["active"]:
            reject(db,request,429,"read_busy",user.id)
    if db.scalar(text("""SELECT COUNT(*) FROM runtime_reads WHERE session_id=:sid
        AND deadline>:now AND state IN ('queued','running')"""),dict(sid=user.sid,now=now)) >= 4:
        reject(db, request, 429, "read_busy", user.id)
    rid, end = new_id(), now+timedelta(seconds=40)
    db.execute(text("""INSERT INTO runtime_reads
        (kind,id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline)
        VALUES (:kind,:id,:uid,:sid,:agent,:host,:scope,'queued',:now,:end)"""),
        dict(kind=kind,id=rid,uid=user.id,sid=user.sid,now=now,end=end,agent=scope["agent"],host=scope["host"],scope=scope["scope"]))
    audit(db,request,TOPICS[kind]+".queue."+rid,user.id,scope["host"])
    if search:
        with _lock:
            if len(_searches)>=256:
                del _searches[next(iter(_searches))]
            _searches[rid]=(time.monotonic()+295,search)
    db.commit()
    return dict(read_id=rid,expires_at=stamp(end))


def claim(db, agent, selection):
    """已持有绑定锁。仅领取当前绑定且类型匹配的任务，交给公共入口校验后提交。"""
    rows = db.execute(text("""SELECT r.*,h.public_id FROM runtime_reads r JOIN hosts h ON h.id=r.host_id
        WHERE r.agent_id=:aid AND r.kind=:kind AND (r.state='queued' OR (r.state='running' AND r.until_at<=:now))
        ORDER BY r.created_at LIMIT 16 FOR UPDATE SKIP LOCKED"""),
        dict(aid=agent.id,kind=selection.type,now=utc())).mappings().all()
    for job in rows:
        if current(db,job) not in ("queued","running"):
            continue
        scope = valid(db,job)
        if not scope:
            finish(db,job,"cancelled")
            continue
        now = utc()
        if job.deadline <= now:
            finish(db,job,"expired")
            continue
        lease, until = new_id(), min(job.deadline,now+timedelta(seconds=15))
        db.execute(text("""UPDATE runtime_reads SET state='running',claims=claims+1,
            lease=:lease,until_at=:until WHERE id=:id"""),dict(lease=lease,until=until,id=job.id))
        return dict(type=job.kind,read_id=job.id,lease_id=lease,expires_at=stamp(until),
                    params=scope["params"],max_bytes=65536)


def submit(rid, data, request, db, agent, kind):
    job = locked(db,rid,kind)
    if not job or job.agent_id != agent.id:
        reject(db,request,404,"unknown_read",agent.id,"agent")
    scope = valid(db,job)
    if not scope:
        finish(db,job,"cancelled")
        reject(db,request,403,"container_denied" if kind == CONTAINERS else "runtime_denied",agent.id,"agent")
    digest = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    if job.lease == str(data.lease_id) and job.digest == digest:
        return Response(status_code=204)
    if current(db,job) != "running" or job.lease != str(data.lease_id) or job.until_at <= utc():
        reject(db,request,409,"stale_read",agent.id,"agent")
    times = [data.observed_at]
    if kind == LOGS:
        if not data.matches(scope["params"],scope["boundary"]):
            reject(db,request,422,"invalid_log_page",agent.id,"agent")
    elif kind in COMMANDS:
        if naive(data.started) < job.created_at - timedelta(seconds=5) or data.observed_at-data.ended > timedelta(seconds=5):
            reject(db,request,422,"invalid_sample",agent.id,"agent")
        times.extend((data.started, data.ended))
    elif kind == CONTAINERS:
        names = {row.id for row in data.items}
        times.extend([data.sampled_at, *(i.sample.at for i in data.items if i.sample)])
    else:
        names = {row.name for row in data.items}
    if kind != LOGS and kind not in COMMANDS and (not names.issubset(scope["params"]["ids"]) or (
            kind == SERVICES and data.status == "ok" and names != set(scope["params"]["ids"]))):
        reject(db,request,403,"resource_denied",agent.id,"agent")
    now = utc()
    if any(t and (not 1970 <= t.year <= 9998 or not -5 <= (now-naive(t)).total_seconds() <= 75) for t in times):
        reject(db,request,422,"invalid_sample",agent.id,"agent")
    db.execute(text("""UPDATE runtime_reads SET state='succeeded',digest=:digest,
        completed_at=:ts WHERE id=:id"""),dict(digest=digest,ts=now,id=job.id))
    audit(db,request,TOPICS[kind]+".result."+job.id,agent.id,agent.host_id,data.status,"agent")
    content = data.model_dump(mode="json",exclude={"lease_id"})
    if kind in COMMANDS:
        content.update(command=COMMANDS[kind], host_id=job.public_id, read_id=job.id)
    # 缓存键包含本次摘要，事务回滚或重放均不能读出未提交的内容。
    key = (job.id, digest)
    with _lock:
        if len(_cache) >= 128:
            del _cache[next(iter(_cache))]
        _cache[key] = (time.monotonic()+295,content)
    db.commit()
    return Response(status_code=204)


def status(host_id, rid, request, db, user, kind):
    lock_binding(db,host_id)
    job = locked(db,rid,kind)
    if not job or job.public_id != str(host_id) or job.user_id != user.id or job.session_id != user.sid:
        reject(db,request,404,"unknown_read",user.id)
    if kind==LOGS and not cached(_searches,job.id):
        finish(db,job,"expired")
        db.commit()
        return {"state":"expired"}
    if not valid(db,job):
        finish(db,job,"cancelled")
        reject(db,request,403,"container_denied" if kind == CONTAINERS else "runtime_denied",user.id)
    state = current(db,job)
    db.commit()
    if state == "succeeded":
        content=cached(_cache,(job.id,job.digest))
        if content is not None:
            if kind==LOGS:
                content=dict(content)
                content["has_more"]=bool(content.pop("cursor"))
            return dict(state=state,**content)
        state = "expired"
    return {"state":state}


def request_read(host_id, data, request, db, user, kind):
    # 查询对象由登记表决定。拒绝并审计覆盖白名单、指定 PID 或请求执行操作的尝试。
    if data or request.query_params:
        reject(db,request,403,"read_only_scope",user.id)
    return create(host_id,request,db,user,kind)


@router.post("/hosts/{host_id}/commands",status_code=202)
def create_ps(host_id: UUID, data: PsQuery, request: Request, db: CreationDB, user: Creator):
    phrase = data.question[:-1] if data.question.endswith(("。","？","?")) else data.question
    kind = INTENTS.get(phrase)
    if request.query_params or not kind:
        reject(db,request,403,"read_only_scope",user.id)
    selector = getattr(request.app.state, "ps_selector", None)
    course = getattr(request.app.state,"course",None)
    if course is not None:
        # 仅隔离启动器安装此门禁。远程等待前释放事务，之后按同一绑定重新授权。
        scope = authorize(db,str(host_id),user.id,user.sid,kind)
        if selector or data.model or not scope or not course.accepts(user,str(host_id)):
            reject(db,request,403,"runtime_denied",user.id)
        audit(db,request,"ps.proposal",user.id,scope["host"])
        db.commit()
        if not course.command(user,str(host_id),kind,data.question):
            reject(db,request,409,"proposal_denied" if course.failed else "course_not_ready",user.id)
        lock_binding(db,host_id)
        if scope != authorize(db,str(host_id),user.id,user.sid,kind):
            reject(db,request,403,"runtime_denied",user.id)
    elif data.model or selector is not None:
        if (not data.model or selector is None or data.question != "列出所有进程"
                or selector.target != (user.id,str(host_id))):
            reject(db,request,403,"runtime_denied",user.id)
        scope = authorize(db,str(host_id),user.id,user.sid,PS)
        if not scope:
            reject(db,request,403,"runtime_denied",user.id)
        audit(db,request,"ps.proposal",user.id,scope["host"])
        db.commit()
        # 不在模型等待期间占用业务连接。只取工具枚举，后续 create 重新校验权限。
        try:
            proposal = selector.select()
        except Exception:
            proposal = None
        if proposal != "list_processes":
            reject(db,request,409,"proposal_denied",user.id)
        lock_binding(db,host_id)
        if scope != authorize(db,str(host_id),user.id,user.sid,PS):
            reject(db,request,403,"runtime_denied",user.id)
    return create(host_id,request,db,user,kind)


def command_provider(request,user):
    state = request.app.state
    model = getattr(state,"command_model",None)
    if (model and model.permits(user) and not getattr(state,"course",None)
            and not getattr(state,"ps_selector",None)):
        return model
    return None


def permits_transcript(model):
    return getattr(model,"allow_transcript",False) is True and getattr(model,"scope",None) is None


@router.post("/hosts/{host_id}/command-proposals")
def propose_command(host_id: UUID, data: command_model.Question, request: Request, db: CreationDB, user: Creator):
    """仅申请工具。先核权及提交费用预占，等待网络期间不占数据库连接。"""
    model = command_provider(request,user)
    host = str(host_id)
    if (not model or not data.consent or request.query_params or
            (data.transcript is not None and not permits_transcript(model))):
        reject(db,request,403,"model_denied",user.id)
    try:
        message = data.message()
    except ValueError:
        reject(db,request,422,"unsafe_question",user.id)
    if data.connection_test and (not hasattr(model,"admin_id") or data.question!="这台机器开机多久了？"):
        reject(db,request,403,"model_denied",user.id)
    if not model.operation.acquire(False):
        reject(db,request,429,"model_busy",user.id)
    try:
        if data.connection_test and str(data.connection_test)!=request.app.state.model_center.revision:
            reject(db,request,409,"center_stale",user.id)
        command_model.lock_quota(db,request,user,model)
        # 不向模型发送主机、账号或历史。将工具范围缩小到当前可见集合。
        scopes = {kind:s for kind in COMMANDS if (s:=authorize(db,host,user.id,user.sid,kind))}
        if hasattr(model,"admin_id") and any(s["role"]!="admin" for s in scopes.values()):
            reject(db,request,403,"model_denied",user.id)
        if data.connection_test and "commands.uptime.v1" not in scopes:
            reject(db,request,403,"runtime_denied",user.id)
        if not scopes or (data.voice_intent and data.voice_intent not in scopes):
            reject(db,request,403,"runtime_denied",user.id)
        remaining = command_model.reserve(db,request,user,model,next(iter(scopes.values()))["host"],"command",data)
        async def before_send():
            # 当前同步路由的私有事件循环。TLS 建连后复核全部即将披露的工具范围。
            with contextmanager(creation_session)() as current:
                if command_provider(request,user) is not model or any(
                        authorize(current,host,user.id,user.sid,k)!=scope for k,scope in scopes.items()):
                    raise PermissionError
        try:
            kind,prompt,completion = model.propose(message,scopes,before_send)
        except Exception as exc:
            verify_instance(db.connection())
            if isinstance(exc,PermissionError):
                reject(db,request,403,"runtime_denied",user.id)
            # 不回传供应商响应、请求头或底层异常。
            if isinstance(exc,(ValueError,KeyError,TypeError,AttributeError,RecursionError)):
                reject(db,request,422,"proposal_denied",user.id)
            reject(db,request,503,"model_unavailable",user.id)
        verify_instance(db.connection())
        if data.voice_intent and kind!=data.voice_intent:
            reject(db,request,422,"proposal_denied",user.id)
        if (command_provider(request,user) is not model or kind not in scopes or
                scopes[kind]!=authorize(db,host,user.id,user.sid,kind)):
            reject(db,request,403,"runtime_denied",user.id)
        if data.connection_test:
            matched = kind=="commands.uptime.v1"
            audit(db,request,"ai.config.test",user.id,result="match" if matched else "mismatch")
            db.commit()
            return dict(matched=matched,remaining=remaining)
        audit(db,request,"ai.propose."+kind,user.id,scopes[kind]["host"],f"{prompt}/{completion}")
        db.commit()
        try:
            ticket = model.remember(user,host,kind,scopes[kind])
        except ValueError:
            verify_instance(db.connection())
            reject(db,request,429,"model_busy",user.id)
        return dict(ticket=ticket,command=COMMANDS[kind],host_id=host,seconds=60,remaining=remaining)
    finally:
        model.operation.release()


@router.post("/hosts/{host_id}/command-confirmations",status_code=202)
def confirm_command(host_id: UUID, data: command_model.Confirmation, request: Request, db: CreationDB, user: Creator):
    model = command_provider(request,user)
    if not model or request.query_params:
        reject(db,request,403,"model_denied",user.id)
    if not model.operation.acquire(False):
        reject(db,request,409,"center_busy",user.id)
    try:
        if command_provider(request,user) is not model:
            reject(db,request,409,"proposal_expired",user.id)
        return confirm_active(host_id,data,request,db,user,model)
    finally:
        model.operation.release()


def confirm_active(host_id,data,request,db,user,model):
    choice = model.consume(user,str(host_id),data.ticket)
    if not choice or COMMANDS.get(choice[0])!=data.command:
        reject(db,request,409,"proposal_expired",user.id)
    if not data.confirm:
        audit(db,request,"ai.discard",user.id)
        db.commit()
        return dict(discarded=True)
    kind,scope = choice
    lock_binding(db,host_id)
    if scope!=authorize(db,str(host_id),user.id,user.sid,kind):
        reject(db,request,403,"runtime_denied",user.id)
    audit(db,request,"ai.confirm."+kind,user.id,scope["host"])
    return create(host_id,request,db,user,kind)


@router.get("/assistant/command-mode")
def command_mode(request: Request, user: User):
    selector = getattr(request.app.state,"ps_selector",None)
    if selector and selector.target[0] == user.id:
        return dict(mode=selector.mode,host=selector.target[1])
    course = getattr(request.app.state,"course",None)
    if course is not None:
        return dict(mode="local",host=course.host,course=course.label,
                    offline_voice=course.bind(user) and local_speech.enabled(request))
    info = dict(mode="local",host=None,offline_voice=local_speech.enabled(request))
    model = command_provider(request,user)
    info["dictation"] = info["offline_voice"] and getattr(getattr(request.app.state,"command_model",None),"scope",None) is None
    if info["dictation"] and local_speech.sensevoice_worker.installed():
        info["sensevoice"] = True
    if model:
        info.update(allow_transcript=permits_transcript(model),provider=model.label,voice_tools={COMMANDS[k]:dict(id=k,text=v[1])
                    for k,v in command_model.TOOLS.items()})
    return info


@router.post("/assistant/local-speech")
def local_voice(request: Request, data: local_speech.Audio, user: User):
    course = getattr(request.app.state,"course",None)
    if data.dictation:
        # 自由听写不参与课程实验，也不签发任何模型语音授权。
        if course is not None or getattr(getattr(request.app.state,"command_model",None),"scope",None) is not None:
            raise HTTPException(403,"speech_disabled")
        return local_speech.transcribe(request,data)
    if course is not None:
        generation = course.begin_voice(user)
        if not generation:
            raise HTTPException(409,"course_not_ready")
    scope = getattr(command_provider(request,user),"scope",None)
    if scope is not None:
        scope.voice(None)
    reply = local_speech.transcribe(request,data)
    if scope is not None and reply.get("text")=="列出所有进程":
        scope.voice(user.sid)
    if course is not None and reply.get("text")=="列出所有进程":
        course.voice(user,generation)
    return reply


@router.get("/hosts/{host_id}/commands/{rid}")
def status_ps(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    kind = db.scalar(text("SELECT kind FROM runtime_reads WHERE id=:rid AND user_id=:uid AND session_id=:sid"),
                     dict(rid=str(rid),uid=user.id,sid=user.sid))
    if kind not in COMMANDS:
        reject(db,request,404,"unknown_read",user.id)
    return status(host_id,rid,request,db,user,kind)


@router.post("/hosts/{host_id}/commands/{rid}/cancel")
def cancel_command(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    # 与领取、提交按相同顺序锁绑定和任务。已领取的进程可能仍在运行，拒收迟到结果。
    lock_binding(db, host_id)
    job = one(db, """SELECT r.*,h.public_id FROM runtime_reads r JOIN hosts h ON h.id=r.host_id
              WHERE r.id=:rid AND h.public_id=:host AND r.user_id=:uid AND r.session_id=:sid FOR UPDATE""",
              rid=str(rid),host=str(host_id),uid=user.id,sid=user.sid)
    if not job or job.kind not in COMMANDS:
        reject(db,request,404,"unknown_read",user.id)
    if not valid(db,job):
        reject(db,request,403,"runtime_denied",user.id)
    state = current(db,job)
    if state in ("queued","running"):
        finish(db,job,"cancelled")
        audit(db,request,TOPICS[job.kind]+".cancel."+job.id,user.id,job.host_id,state)
        state = "cancelled"
    db.commit()
    return {"state":state}


@router.post("/agent/read-requests/{rid}/system-result",status_code=204)
def submit_system(rid: UUID, data: SystemResult, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,data.operation)


@router.post("/agent/read-requests/{rid}/ps-result",status_code=204)
def submit_ps(rid: UUID, data: PsResult, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,PS)


@router.post("/hosts/{host_id}/containers",status_code=202)
def create_containers(host_id: UUID, data: containers.Query, request: Request, db: CreationDB, user: Creator):
    return create(host_id,request,db,user,CONTAINERS)


@router.get("/hosts/{host_id}/containers/{rid}")
def status_containers(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    return status(host_id,rid,request,db,user,CONTAINERS)


@router.post("/agent/read-requests/{rid}/container-result",status_code=204)
def submit_containers(rid: UUID, data: containers.Result, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,CONTAINERS)


@router.post("/hosts/{host_id}/processes",status_code=202)
def create_processes(host_id: UUID, data: dict, request: Request, db: CreationDB, user: Creator):
    return request_read(host_id,data,request,db,user,PROCESSES)


@router.get("/hosts/{host_id}/processes/{rid}")
def status_processes(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    return status(host_id,rid,request,db,user,PROCESSES)


@router.post("/agent/read-requests/{rid}/process-result",status_code=204)
def submit_processes(rid: UUID, data: ProcessResult, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,PROCESSES)


@router.post("/hosts/{host_id}/services",status_code=202)
def create_services(host_id: UUID, data: dict, request: Request, db: CreationDB, user: Creator):
    return request_read(host_id,data,request,db,user,SERVICES)


@router.get("/hosts/{host_id}/services/{rid}")
def status_services(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    return status(host_id,rid,request,db,user,SERVICES)


@router.post("/agent/read-requests/{rid}/service-result",status_code=204)
def submit_services(rid: UUID, data: ServiceResult, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,SERVICES)


@router.get("/hosts/{host_id}/logs")
def log_sources(host_id: UUID, request: Request, db: DB, user: User):
    lock_binding(db,host_id)
    host=str(host_id)
    grants={}
    visible=[]
    for source in log_search.sources(host).values():
        if user.id not in source.readers:
            continue
        if source.agent_id not in grants:
            grants[source.agent_id]=binding(db,host,user.id,user.sid,source.agent_id)
        if grants[source.agent_id]:
            visible.append(source.public())
    if not visible:
        reject(db,request,403,"log_denied",user.id)
    return {"sources":visible}


@router.post("/hosts/{host_id}/logs",status_code=202)
def create_logs(host_id: UUID, data: log_search.Query | log_search.Next,
                request: Request, db: CreationDB, user: Creator):
    if request.query_params:
        reject(db,request,403,"log_denied",user.id)
    return create(host_id,request,db,user,LOGS,data)


@router.get("/hosts/{host_id}/logs/{rid}")
def status_logs(host_id: UUID, rid: UUID, request: Request, db: DB, user: User):
    return status(host_id,rid,request,db,user,LOGS)


@router.post("/agent/read-requests/{rid}/log-page",status_code=204)
def submit_logs(rid: UUID, data: log_search.Result, request: Request, db: DB, agent: Agent):
    return submit(rid,data,request,db,agent,LOGS)
