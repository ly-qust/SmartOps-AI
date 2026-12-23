"""单源 Nginx 证据。仅接受检查 ID，按绑定复核，绝不下发文件路径。"""
import hashlib
import json
from datetime import timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import text

from .contracts import Contract
from .database import PRIVATE
from .management import DB
from .security import agent_identity, audit, new_id, one, reject, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")
User = Annotated[object, Depends(session_user)]
Agent = Annotated[object, Depends(agent_identity)]
CONFIG = PRIVATE / "log-source.json"
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
Number = Annotated[int, Field(strict=True, gt=0, lt=2**63)]
Code = Annotated[int, Field(strict=True, ge=100, le=599)]


class Source(Contract):
    source: Key
    probe_id: UUID
    host_id: UUID
    agent_id: UUID
    readers: list[Number] = Field(min_length=1, max_length=100)


class Query(Contract):
    source: Key
    check_id: Number


SystemType = Literal["commands.df.v1","commands.free.v1","commands.ss.v1","commands.uptime.v1"]
ReadType = Literal["logs.tail", "logs.search", "containers.list", "processes.list", "services.status", "commands.ps.v1"] | SystemType


class Claim(Contract):
    """旧读取器发送空对象。显式声明只缩小领取范围，不能授予资源权限。"""
    type: ReadType = "logs.tail"
    source: Key | None = None

    @model_validator(mode="after")
    def validate_source(self):
        if "source" in self.model_fields_set and (self.source is None or self.type != "logs.tail"):
            raise ValueError("invalid source")
        return self


class Lease(Contract):
    """提交前验证公共字段。各队列负责生成本类型的白名单参数。"""
    type: ReadType
    read_id: UUID
    lease_id: UUID
    expires_at: AwareDatetime
    max_bytes: int = Field(strict=True, ge=1, le=65536)
    params: dict


class Entry(Contract):
    at: AwareDatetime
    source: Key
    request_id: UUID | None
    status: Code
    upstream: Code | None


class Result(Contract):
    lease_id: UUID
    observed_at: AwareDatetime
    status: Literal["ok","rotated","truncated","timeout","restricted","unavailable","invalid"]
    entries: list[Entry] = Field(max_length=64)


def naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def authorize(db, uid, sid, *, lock=True):
    """来源白名单、有效会话、网站和主机读权缺一不可。管理员也须列入来源。"""
    try:
        if CONFIG.stat().st_size > 16384:
            return None
        cfg = Source.model_validate_json(CONFIG.read_bytes())
    except (OSError, ValueError):
        return None
    if uid not in cfg.readers:
        return None
    now = utc()
    row = one(db, """SELECT a.id agent,h.id host,p.id probe,p.location
        FROM agents a JOIN hosts h ON h.active_agent_id=a.id AND h.id=a.host_id
        JOIN agent_credentials c ON c.agent_id=a.id
        JOIN probes p ON p.public_id=:pid
        JOIN sessions s ON s.id=:sid JOIN users u ON u.id=s.user_id
        LEFT JOIN host_grants g ON g.host_id=h.id AND g.user_id=u.id
        LEFT JOIN probe_grants r ON r.probe_id=p.id AND r.user_id=u.id
        WHERE a.public_id=:aid AND h.public_id=:hid AND u.id=:uid
        AND u.disabled_at IS NULL AND s.revoked_at IS NULL AND s.expires_at>:now
        AND s.touched_at>:cutoff AND a.revoked_at IS NULL AND h.archived_at IS NULL
        AND c.revoked_at IS NULL AND c.expires_at>:now
        AND (u.role='admin' OR (u.role IN ('viewer','operator') AND g.enabled=1
        AND JSON_CONTAINS(r.rights,'"read"'))) """ + (" FOR SHARE" if lock else ""),
        pid=str(cfg.probe_id),hid=str(cfg.host_id),aid=str(cfg.agent_id),uid=uid,sid=sid,
        now=now,cutoff=now-timedelta(minutes=30))
    if not row:
        return None
    scope = hashlib.sha256(cfg.model_dump_json(exclude={"readers"}).encode()).hexdigest()
    return dict(row,scope=scope,source=cfg.source,host_id=str(cfg.host_id))


def history(db, user, probe, begin, stop):
    scope = authorize(db,user.id,user.sid)
    if not scope or scope["probe"] != probe:
        return None, {}
    # 只取同一来源、同一绑定下的最终唯一证据。普通网站读权看不到上游状态。
    refs = db.execute(text("""SELECT l.check_id,l.id,l.upstream FROM site_checks c
        JOIN log_reads l ON l.id=(SELECT r.id FROM log_reads r
            WHERE r.check_id=c.id AND r.scope=:scope AND r.state='succeeded'
            ORDER BY r.completed_at DESC,r.id DESC LIMIT 1)
        WHERE c.probe_id=:pid AND c.scheduled_at>=:begin AND c.scheduled_at<:stop
        AND l.outcome='unique' LIMIT 1000"""),
        dict(pid=probe,begin=begin,stop=stop,scope=scope["scope"])).all()
    return dict(source=scope["source"],host_id=scope["host_id"]), {r.check_id:r for r in refs}


def lock_job(db,rid):
    return one(db,"SELECT * FROM log_reads WHERE id=:id FOR UPDATE",id=str(rid))


def valid(db,job):
    scope = authorize(db,job.user_id,job.session_id)
    if scope and scope["scope"]==job.scope and scope["agent"]==job.agent_id:
        return scope


def finish(db,job,state):
    db.execute(text("""UPDATE log_reads SET state=:s,completed_at=:now
        WHERE id=:id AND state IN ('queued','running')"""),dict(id=job.id,s=state,now=utc()))


def current(db,job):
    if job.state in ("running","queued"):
        if job.deadline<=utc():
            finish(db,job,"expired")
        elif job.state=="running" and job.until_at<=utc() and job.claims>=2:
            finish(db,job,"failed")
        else:
            return job
        return lock_job(db,job.id)
    return job


def check(db,pk,scope):
    return one(db,"""SELECT id,scheduled_at,deadline,attempts,final_request_id FROM site_checks
        WHERE id=:pk AND probe_id=:pid AND location=:loc AND final_request_id IS NOT NULL""",
        pk=pk,pid=scope["probe"],loc=scope["location"])


def params(row,scope):
    attempts=json.loads(row.attempts)
    return dict(source=scope["source"],start=stamp(row.scheduled_at-timedelta(seconds=5)),
                end=stamp(row.deadline+timedelta(seconds=5)),
                ids=[a["request_id"] for a in attempts],code=attempts[-1]["status"])


@router.post("/hosts/{host_id}/read-requests",status_code=202)
def create(host_id:UUID,data:Query,request:Request,db:DB,user:User):
    # 和 agent_identity 同序先锁绑定，再锁会话，防止建单和回传互等。
    one(db,"""SELECT id FROM agents WHERE id=(SELECT active_agent_id FROM hosts
        WHERE public_id=:host) FOR SHARE""",host=str(host_id))
    # 同一会话串行建单，重复点击只返回正在执行的原请求。
    one(db,"SELECT id FROM sessions WHERE id=:s FOR UPDATE",s=user.sid)
    scope=authorize(db,user.id,user.sid)
    if (not scope or scope["source"]!=data.source or scope["host_id"]!=str(host_id)
            or not check(db,data.check_id,scope)):
        reject(db,request,403,"log_denied",user.id)
    now=utc()
    job=one(db,"""SELECT id,deadline FROM log_reads WHERE session_id=:sid AND scope=:scope
        AND check_id=:pk AND state IN ('queued','running') AND deadline>:now LIMIT 1 FOR UPDATE""",
        sid=user.sid,scope=scope["scope"],pk=data.check_id,now=now)
    if job:
        return dict(read_id=job.id,expires_at=stamp(job.deadline))
    if db.scalar(text("""SELECT COUNT(*) FROM log_reads WHERE session_id=:sid
        AND state IN ('queued','running') AND deadline>:now"""),dict(sid=user.sid,now=now))>=4:
        reject(db,request,429,"read_busy",user.id)
    rid,end=new_id(),now+timedelta(seconds=40)
    db.execute(text("""INSERT INTO log_reads
        (id,user_id,session_id,agent_id,check_id,scope,state,created_at,deadline)
        VALUES (:rid,:uid,:sid,:agent,:pk,:scope,'queued',:now,:end)"""),
        dict(rid=rid,uid=user.id,sid=user.sid,agent=scope["agent"],pk=data.check_id,
             scope=scope["scope"],now=now,end=end))
    audit(db,request,"logs.queue."+rid,user.id,scope["host"])
    db.commit()
    return dict(read_id=rid,expires_at=stamp(end))


def claim_log(db, agent, selection):
    """持有绑定锁后锁定本类型候选。来源不匹配时保留任务给其他读取器。"""
    now=utc()
    rows=db.execute(text("""SELECT * FROM log_reads WHERE agent_id=:aid AND
        (state='queued' OR (state='running' AND until_at<=:now))
        ORDER BY created_at LIMIT 16 FOR UPDATE SKIP LOCKED"""),dict(aid=agent.id,now=now)).mappings().all()
    for job in rows:
        if current(db,job).state not in ("queued","running"):
            continue
        scope=valid(db,job)
        row=check(db,job.check_id,scope) if scope else None
        if not row:
            finish(db,job,"cancelled")
            continue
        if selection.source is not None and selection.source != scope["source"]:
            continue
        now = utc()
        if job.deadline <= now:
            finish(db, job, "expired")
            continue
        lease=new_id()
        until=min(job.deadline,now+timedelta(seconds=15))
        db.execute(text("""UPDATE log_reads SET lease=:lease,until_at=:until,
            claims=claims+1,state='running' WHERE id=:id"""),dict(lease=lease,until=until,id=job.id))
        return dict(read_id=job.id,lease_id=lease,expires_at=stamp(until),type="logs.tail",
                    max_bytes=65536,params=params(row,scope))


# 仅注册实际可用的队列。适配器在同一事务内复核授权并分配租约，不能自行提交。
CLAIMERS = {"logs.tail": claim_log}


@router.post("/agent/read-requests/claim")
def claim(request: Request, db: DB, agent: Agent, selection: Claim | None = None):
    if selection is None:
        # 兼容无正文请求，显式 JSON null 不得回退到日志队列。
        if int(request.headers["content-length"]):
            raise HTTPException(422, "invalid_parameters")
        selection = Claim()
    adapter = CLAIMERS.get(selection.type)
    job = adapter(db, agent, selection) if adapter else None
    if job is not None:
        try:
            lease = Lease.model_validate(job)
            if lease.type != selection.type:
                raise ValueError("type mismatch")
            job = lease.model_dump(mode="json")
        except ValueError:
            # 适配器错误不能把已领取状态提交，也不回显内部参数。
            db.rollback()
            raise HTTPException(503, "invalid_read_adapter") from None
    db.commit()
    return job if job is not None else Response(status_code=204)


def correlate(row,scope,data):
    """按尝试严格核对。重复标识、无响应码、日志不完整均不能补上游事实。"""
    if data.status!="ok":
        return data.status,[],None
    start,end=row.scheduled_at-timedelta(seconds=5),row.deadline+timedelta(seconds=5)
    entries=[e for e in data.entries if e.source==scope["source"] and
             1970<=e.at.year<=9998 and start<=naive(e.at)<end]
    attempts=json.loads(row.attempts)
    matches=[]
    proof=None
    for a in attempts:
        same=[e for e in entries if str(e.request_id)==a["request_id"]]
        if a["status"] is None:
            kind="no_response"
        elif len(same)>1 or (same and same[0].status!=a["status"]):
            kind="conflict"
        elif same:
            kind="unique"
            if a["request_id"]==row.final_request_id:
                proof=same[0]
        elif any(e.request_id is None and e.status==a["status"] for e in entries):
            kind="candidate"
        else:
            kind="empty"
        matches.append(kind)
    return matches[-1],matches,proof


@router.post("/agent/read-requests/{rid}/result",status_code=204)
def submit(rid:UUID,data:Result,request:Request,db:DB,agent:Agent):
    job=lock_job(db,rid)
    if not job or job.agent_id!=agent.id:
        reject(db,request,404,"unknown_read",agent.id,"agent")
    scope=valid(db,job)
    if not scope:
        finish(db,job,"cancelled")
        reject(db,request,403,"log_denied",agent.id,"agent")
    job=current(db,job)
    digest=hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    if job.lease==str(data.lease_id) and job.digest==digest:
        return Response(status_code=204)
    if job.state!="running" or job.lease!=str(data.lease_id) or job.until_at<=utc():
        reject(db,request,409,"stale_read",agent.id,"agent")
    row=check(db,job.check_id,scope)
    outcome,matches,proof=correlate(row,scope,data)
    state="succeeded" if data.status=="ok" else "failed"
    # 只持久化判定与受限的最终引用，未经验证的行不入库。
    db.execute(text("""UPDATE log_reads SET state=:s,digest=:digest,completed_at=:ts,
        matches=:m,outcome=:outcome,matched_at=:at,upstream=:up WHERE id=:id"""),
        dict(s=state,digest=digest,ts=utc(),m=json.dumps(matches),outcome=outcome,id=job.id,
             at=naive(proof.at) if proof else None,up=proof.upstream if proof else None))
    audit(db,request,"logs.result."+job.id,agent.id,agent.host_id,outcome,"agent")
    db.commit()
    return Response(status_code=204)


def owned(db,rid,user,request):
    # 先定位不可变的绑定，再按 Agent → 请求顺序取锁。轮询/取消与回传不会倒序等待。
    one(db,"""SELECT id FROM agents WHERE id=(SELECT agent_id FROM log_reads
        WHERE id=:rid AND session_id=:sid AND user_id=:uid) FOR SHARE""",
        rid=str(rid),sid=user.sid,uid=user.id)
    job=lock_job(db,rid)
    if not job or job.user_id!=user.id or job.session_id!=user.sid:
        reject(db,request,404,"unknown_read",user.id)
    if not valid(db,job):
        finish(db,job,"cancelled")
        reject(db,request,403,"log_denied",user.id)
    return current(db,job)


@router.get("/read-requests/{rid}")
def status(rid:UUID,db:DB,user:User,request:Request):
    job=owned(db,rid,user,request)
    db.commit()
    return dict(state=job.state,outcome=job.outcome,matches=json.loads(job.matches or "[]"),
                upstream=job.upstream,at=stamp(job.matched_at),check_id=job.check_id)


@router.post("/read-requests/{rid}/cancel",status_code=204)
def cancel(rid:UUID,db:DB,user:User,request:Request):
    job=owned(db,rid,user,request)
    if job.state in ("queued","running"):
        finish(db,job,"cancelled")
        audit(db,request,"logs.cancel."+job.id,user.id)
    db.commit()
    return Response(status_code=204)
