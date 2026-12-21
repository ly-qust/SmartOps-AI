"""共享只读任务。路由指定类型，领取、回传和用户读回都必须匹配同一类型与绑定。"""
from datetime import timedelta
import hashlib
import json
from threading import Lock
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import containers, log_search
from .database import PRIVATE, app_engine, verify_instance
from .log_reads import Agent, DB, User, naive
from .runtime_contracts import ProcessResult, ServiceResult, RuntimeSources
from .security import audit, new_id, one, reject, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")
CONFIG = PRIVATE / "runtime-sources.json"
CONTAINERS = "containers.list"
PROCESSES = "processes.list"
SERVICES = "services.status"
LOGS = "logs.search"
TOPICS = {CONTAINERS:"containers", PROCESSES:"processes", SERVICES:"services", LOGS:"logs"}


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
            sources = cfg.processes if kind == PROCESSES else cfg.services
        source, = [s for s in sources if str(s.host_id) == host]
    except (OSError, ValueError):
        return None
    if uid not in source.readers or len(set(source.ids)) != len(source.ids):
        return None
    row=binding(db,host,uid,sid,source.agent_id)
    if row:
        return dict(row,params={"ids":source.ids},scope=hashlib.sha256(source.model_dump_json().encode()).hexdigest())


def binding(db,host,uid,sid,agent_id):
    now = utc()
    return one(db, """SELECT a.id agent,h.id host FROM hosts h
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
    elif job.claims >= 2 and job.until_at <= utc():
        state = "failed"
    else:
        return job.state
    finish(db, job, state)
    return state


def create(host_id, request, db, user, kind, query=None):
    lock_binding(db, host_id)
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
    elif kind == CONTAINERS:
        names = {row.id for row in data.items}
        times.extend([data.sampled_at, *(i.sample.at for i in data.items if i.sample)])
    else:
        names = {row.name for row in data.items}
    if kind != LOGS and (not names.issubset(scope["params"]["ids"]) or (
            kind == SERVICES and data.status == "ok" and names != set(scope["params"]["ids"]))):
        reject(db,request,403,"resource_denied",agent.id,"agent")
    now = utc()
    if any(t and (not 1970 <= t.year <= 9998 or not -5 <= (now-naive(t)).total_seconds() <= 75) for t in times):
        reject(db,request,422,"invalid_sample",agent.id,"agent")
    db.execute(text("""UPDATE runtime_reads SET state='succeeded',digest=:digest,
        completed_at=:ts WHERE id=:id"""),dict(digest=digest,ts=now,id=job.id))
    audit(db,request,TOPICS[kind]+".result."+job.id,agent.id,agent.host_id,data.status,"agent")
    content = data.model_dump(mode="json",exclude={"lease_id"})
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
