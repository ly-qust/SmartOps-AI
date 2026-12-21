"""无人值守的容器退出告警。上报只提供事实，意图和读权由平台独立决定。"""
from collections import OrderedDict
from datetime import datetime, timedelta
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import column, select, table, text, tuple_

from . import containers
from .contracts import Contract, Count
from .database import PRIVATE
from .log_reads import DB, User, naive
from .runtime_reads import CreationDB, binding, lock_binding
from .security import agent_identity, audit, one, reject, stamp, utc

router = APIRouter(prefix="/api/v1")
CONFIG = PRIVATE / "container-exits.json"
EPOCH = datetime(1970,1,1)


def instant(ns):
    return EPOCH + timedelta(microseconds=ns//1000)


class Window(Contract):
    start: AwareDatetime
    stop: AwareDatetime

    @model_validator(mode="after")
    def valid(self):
        if not (1970<=self.start.year<=2261 and 1970<=self.stop.year<=2261 and
                timedelta(0)<self.stop-self.start<=timedelta(days=1)):
            raise ValueError("invalid plan")
        return self


class Rule(Contract):
    host_id: UUID
    agent_id: UUID
    id: containers.ContainerId
    since: AwareDatetime
    expected: bool = Field(strict=True)
    plans: list[Window] = Field(default_factory=list,max_length=16)

    @model_validator(mode="after")
    def ordered(self):
        if not 1970<=self.since.year<=2261:
            raise ValueError("invalid start")
        plans=sorted(self.plans,key=lambda p:p.start)
        if any(a.stop>b.start for a,b in zip(plans,plans[1:])):
            raise ValueError("overlapping plans")
        return self

    def decide(self,at):
        for plan in self.plans:
            if naive(plan.start)<=at<naive(plan.stop):
                return "planned",naive(plan.start),naive(plan.stop)
        return ("unexpected" if self.expected else "unknown"),None,None


class Policies(Contract):
    rules: list[Rule] = Field(max_length=800)


def registered(host):
    try:
        if max(CONFIG.stat().st_size,containers.CONFIG.stat().st_size)>131072:
            return None
        source, = [s for s in containers.Sources.model_validate_json(containers.CONFIG.read_bytes()).sources
                   if str(s.host_id)==host]
        rules = [r for r in Policies.model_validate_json(CONFIG.read_bytes()).rules
                 if str(r.host_id)==host and r.agent_id==source.agent_id]
        mapping = {r.id:r for r in rules}
        if (mapping and len(mapping)==len(rules) and len(set(source.ids))==len(source.ids)
                and mapping.keys()<=set(source.ids)):
            return source,mapping
    except (OSError,ValueError,OverflowError):
        pass
    return None


class Exit(Contract):
    id: containers.ContainerId
    died_ns: Count
    exit_code: Annotated[int, Field(strict=True,ge=0,lt=2**32)] | None
    operation: Literal["start","kill","restart","stop","pause","unpause"] | None
    operation_ns: Count | None

    @model_validator(mode="after")
    def valid(self):
        if (self.operation is None)!=(self.operation_ns is None) or (
                self.operation_ns is not None and not 0<self.died_ns-self.operation_ns<=300_000_000_000):
            raise ValueError("invalid operation")
        return self


class Report(Contract):
    ids: list[containers.ContainerId] = Field(min_length=1,max_length=8)
    sampled_ns: Count
    status: Literal["ok","partial","restricted","unavailable"]
    events: list[Exit] = Field(max_length=128)

    @model_validator(mode="after")
    def consistent(self):
        if (len(set(self.ids))!=len(self.ids) or
                (self.events and self.status not in ("ok","partial")) or
                len({(e.id,e.died_ns) for e in self.events})!=len(self.events) or
                any(e.id not in self.ids or not 0<=self.sampled_ns-e.died_ns<=300_000_000_000
                    for e in self.events)):
            raise ValueError("invalid exit batch")
        return self


# 单实例只缓存采集健康度。重启、淘汰、超过 75 秒都不能推断本机没有退出。
_health = OrderedDict()
_lock = Lock()


def mark(key,data):
    with _lock:
        if key not in _health or data.sampled_ns>_health[key][0]:
            _health[key]=(data.sampled_ns,data.status)
            _health.move_to_end(key)
            if len(_health)>100:
                _health.popitem(last=False)


def sender(request: Request,db: CreationDB):
    # 与建单一样在 READ COMMITTED 下锁绑定。不同主机首次并发写入时避免锁住同一空索引间隙。
    return agent_identity(request,db)


@router.post("/agent/container-exits")
def submit(data: Report,request: Request,db: CreationDB,agent=Depends(sender)):
    # 认证、查重和落库共用同一事务，绑定锁使同一 Agent 的重试串行化。
    owner=one(db,"""SELECT h.public_id host,a.public_id agent FROM hosts h JOIN agents a
        ON h.active_agent_id=a.id WHERE a.id=:id FOR SHARE""",id=agent.id)
    config=registered(owner.host)
    if (request.query_params or not config or str(config[0].agent_id)!=owner.agent
            or set(data.ids)!=config[1].keys()):
        reject(db,request,403,"exit_denied",agent.id,"agent")
    now=utc()
    if not -5<=(now-instant(data.sampled_ns)).total_seconds()<=75:
        reject(db,request,422,"exit_stale",agent.id,"agent")
    rules=config[1]
    rows=[e for e in data.events if instant(e.died_ns)>=naive(rules[e.id].since)]
    known={}
    if rows:
        t=table("container_exits",*(column(k) for k in ("host_id","container_id","died_ns","exit_code")))
        pairs=[(e.id,e.died_ns) for e in rows]
        query=select(t.c.container_id,t.c.died_ns,t.c.exit_code).where(
            t.c.host_id==agent.host_id,tuple_(t.c.container_id,t.c.died_ns).in_(pairs))
        known={(cid,ns):code for cid,ns,code in db.execute(query)}
    pending=[]
    for e in rows:
        key=(e.id,e.died_ns)
        if key in known:
            if known[key]!=e.exit_code:
                reject(db,request,409,"exit_conflict",agent.id,"agent")
            continue
        verdict,start,stop=rules[e.id].decide(instant(e.died_ns))
        pending.append(dict(**e.model_dump(),host=agent.host_id,agent=agent.id,verdict=verdict,
                            start=start,stop=stop,now=now))
    if pending:
        db.execute(text("""INSERT INTO container_exits
            (host_id,agent_id,container_id,died_ns,exit_code,operation,operation_ns,verdict,plan_start,plan_stop,received_at)
            VALUES (:host,:agent,:id,:died_ns,:exit_code,:operation,:operation_ns,:verdict,:start,:stop,:now)"""),pending)
        audit(db,request,"container.exits",agent.id,agent.host_id,"ok","agent")
    db.commit()
    mark((agent.id,tuple(sorted(rules))),data)
    return {"inserted":len(pending)}


@router.get("/hosts/{host_id}/container-exits")
def feed(host_id: UUID,request: Request,db: DB,user: User):
    host=str(host_id)
    lock_binding(db,host_id)
    cfg=registered(host)
    scope=binding(db,host,user.id,user.sid,cfg[0].agent_id) if cfg and user.id in cfg[0].readers else None
    if not scope or request.query_params:
        reject(db,request,403,"exit_denied",user.id)
    rules=cfg[1]
    # 只查询仍获准的实例，每个实例限定登记起点，按纳秒归并最近 50 条。
    items=[]
    for cid,rule in rules.items():
        delta=naive(rule.since)-EPOCH
        lower=max(0,min(2**63-1,delta//timedelta(microseconds=1)*1000))
        rows=db.execute(text("""SELECT * FROM container_exits WHERE host_id=:host AND agent_id=:agent
                AND container_id=:cid AND died_ns>=:lower ORDER BY died_ns DESC LIMIT 51 FOR SHARE"""),
                dict(**scope,cid=cid,lower=lower)).mappings()
        for row in rows:
            items.append(dict(container_id=cid,at=stamp(instant(row.died_ns)),ns=str(row.died_ns),
                              exit_code=row.exit_code,verdict=row.verdict,operation=row.operation,
                              operation_at=stamp(instant(row.operation_ns)) if row.operation_ns else None,
                              plan_start=stamp(row.plan_start),plan_stop=stamp(row.plan_stop)))
    items.sort(key=lambda i:(int(i["ns"]),i["container_id"]),reverse=True)
    with _lock:
        ns,status=_health.get((scope["agent"],tuple(sorted(rules))),(0,"unknown"))
    if ns and (utc()-instant(ns)).total_seconds()>75:
        status="stale"
    return dict(status=status,sampled_at=stamp(instant(ns)) if ns else None,
                items=items[:50],more=len(items)>50)
