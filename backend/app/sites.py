"""网站和告警 API。网站授权与主机授权互不推导。"""
import json
from datetime import datetime,timedelta,timezone
from typing import Annotated,Literal
from uuid import UUID

from fastapi import APIRouter,Depends,Path,Query,Request
from pydantic import Field,model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from . import egress, log_reads
from .contracts import Contract
from .management import DB,Admin
from .queries import HOSTS,access,host_info
from .security import session_user,one,fail,reject,new_id,utc,stamp,audit

router = APIRouter(prefix="/api/v1")
User = Annotated[object,Depends(session_user)]
Number = Annotated[int,Path(gt=0,le=2**63-1)]
Action = Literal["ack","note","close"]
ALL = ["read","configure","ack","note","close"]


class Rule(Contract):
    interval_s: Literal[10,30,60,300] = 30
    timeout_s: int = Field(default=3,ge=1,le=15,strict=True)
    retries: int = Field(default=1,ge=0,le=2,strict=True)
    failures: int = Field(default=3,ge=1,le=30,strict=True)
    successes: int = Field(default=2,ge=1,le=30,strict=True)
    codes: list[Annotated[int,Field(ge=200,le=299,strict=True)]] = Field(default=[200],min_length=1,max_length=32)
    level: Literal["info","warning","critical"] = "warning"

    @model_validator(mode="after")
    def budget(self):
        if self.timeout_s*(1+self.retries)+2>=self.interval_s:
            raise ValueError("budget must fit interval")
        return self


class Create(Contract):
    name: str = Field(max_length=80,pattern=r"^[\w.-][\w. -]*$")
    endpoint: egress.Key
    route: egress.Key | None = None
    hosts: list[UUID] = Field(default=[],max_length=20)
    rule: Rule


class Rights(Contract):
    rights: list[Literal["read","configure","ack","note","close"]] = Field(max_length=5)


class Routing(Contract):
    route: egress.Key | None


class Comment(Contract):
    note: str = Field(min_length=1,max_length=512,pattern=r"\S")


def policy():
    try:
        return egress.load()
    except egress.Denied:
        fail(422,"invalid_policy")


@router.get("/probes/options")
def options(user: Admin):
    cfg = policy()
    return dict(targets=[dict(key=k,location=v.location,url=f"{v.scheme}://{v.host}:{v.port}{v.path}")
                        for k,v in cfg.targets.items()],routes=list(cfg.mail))


@router.post("/probes",status_code=201)
def create(data: Create, request: Request, db: DB, user: Admin):
    cfg = policy()
    target = cfg.targets.get(data.endpoint)
    if not target or (data.route and data.route not in cfg.mail):
        reject(db,request,422,"invalid_policy",user.id)
    pid = new_id()
    links = []
    for uid in sorted(set(data.hosts)):
        host = one(db,"SELECT id FROM hosts WHERE public_id=:uid AND archived_at IS NULL FOR SHARE",uid=str(uid))
        if not host:
            reject(db,request,404,"not_found",user.id)
        links.append(host.id)
    try:
        pk = db.execute(text("""INSERT INTO probes
            (public_id,name,endpoint,location,policy,route,audience,rule_json,next_at)
            VALUES (:id,:name,:target,:loc,:policy,:route,:scope,:rule,:ts)"""),
            dict(id=pid,name=data.name,target=data.endpoint,loc=target.location,policy=target.identity(),
                 route=data.route,scope=cfg.mail[data.route].identity() if data.route else None,
                 rule=data.rule.model_dump_json(),ts=utc())).lastrowid
    except IntegrityError:
        db.rollback()
        reject(db,request,409,"site_exists",user.id)
    for host in links:
        db.execute(text("INSERT INTO probe_hosts(probe_id,host_id) VALUES (:pk,:host)"),dict(pk=pk,host=host))
    audit(db,request,"probe.create."+pid,user.id)
    db.commit()
    return {"id":pid}


def rights(user,raw):
    if user.role=="admin":
        return ALL
    permissions = json.loads(raw or "[]")
    if "read" not in permissions:
        return []
    return permissions if user.role=="operator" else ["read"]


SCOPE = """ FROM probes p LEFT JOIN probe_grants g ON p.id=g.probe_id AND g.user_id=:uid
    WHERE (:admin=1 OR JSON_CONTAINS(g.rights,'"read"'))"""


@router.get("/probes")
def probes(db: DB,user: User,cursor: int=Query(0,ge=0,le=2**63-1)):
    rows = db.execute(text("SELECT p.*,g.rights"+SCOPE+" AND p.id>:cursor ORDER BY p.id LIMIT 101"),
                      dict(cursor=cursor,**access(user))).mappings().all()
    items = []
    now = utc()
    for p in rows[:100]:
        rule = json.loads(p.rule_json)
        stale = now>p.next_at+timedelta(seconds=rule["timeout_s"]*(1+rule["retries"])+2)
        items.append(dict(id=p.public_id,name=p.name,endpoint=p.endpoint,location=p.location,
            route=p.route if user.role=="admin" else None,mail_enabled=bool(p.route),rule=rule,
            state="unknown" if stale else p.state,streak=0 if stale else p.streak,stale=stale,
            since_at=None if stale else stamp(p.since_at),version=p.version,
            last_at=stamp(p.last_at),next_at=stamp(p.next_at),active_id=p.active_id,
            rights=rights(user,p.rights)))
    return dict(items=items,next_cursor=rows[99].id if len(rows)>100 else None)


def visible(db,user,pid,action="read"):
    # 写入用当前读重新检查账号、会话、对象授权，杜绝提交撤权后的旧快照写入。
    lock = action!="read"
    if lock:
        actor = one(db,"SELECT role,disabled_at FROM users WHERE id=:pk FOR SHARE",pk=user.id)
        session = one(db,"SELECT revoked_at,expires_at FROM sessions WHERE id=:pk FOR SHARE",pk=user.sid)
        if actor.disabled_at or actor.role!=user.role or session.revoked_at or session.expires_at<=utc():
            fail(401,"login_required")
    site = one(db,"SELECT p.*,g.rights"+SCOPE+" AND p.public_id=:pid"+(" FOR UPDATE" if lock else ""),
               pid=str(pid),**access(user))
    if not site:
        fail(404,"not_found")
    if action not in rights(user,site.rights):
        fail(403,"forbidden")
    return site


@router.get("/probes/{pid}/grants")
def list_grants(pid:UUID,db:DB,user:Admin):
    p = visible(db,user,pid)
    rows = db.execute(text("SELECT user_id,rights FROM probe_grants WHERE probe_id=:pk"),
                      dict(pk=p.id)).mappings()
    return {r.user_id:json.loads(r.rights) for r in rows}


@router.put("/probes/{pid}/mail",status_code=204)
def route_mail(pid:UUID,data:Routing,request:Request,db:DB,user:Admin):
    channel = policy().mail.get(data.route) if data.route else None
    if data.route and not channel:
        reject(db,request,422,"invalid_policy",user.id)
    site = one(db,"SELECT id,active_id FROM probes WHERE public_id=:pid FOR UPDATE",pid=str(pid))
    if not site:
        fail(404,"not_found")
    if site.active_id:
        reject(db,request,409,"site_busy",user.id)
    db.execute(text("UPDATE probes SET route=:route,audience=:scope WHERE id=:pk"),
               dict(route=data.route,scope=channel.identity() if channel else None,pk=site.id))
    audit(db,request,"probe.mail."+str(pid),user.id)
    db.commit()


@router.put("/probes/{pid}/grants/{uid}",status_code=204)
def grant(pid:UUID,uid:Number,data:Rights,request:Request,db:DB,user:Admin):
    p = visible(db,user,pid)
    target = one(db,"SELECT role FROM users WHERE id=:uid FOR UPDATE",uid=uid)
    if not target or target.role=="admin" or (data.rights and "read" not in data.rights) or (
            target.role=="viewer" and set(data.rights)-{"read"}):
        reject(db,request,422,"invalid_rights",user.id)
    db.execute(text("""INSERT INTO probe_grants(probe_id,user_id,rights) VALUES (:pk,:uid,:r)
        ON DUPLICATE KEY UPDATE rights=:r"""),dict(pk=p.id,uid=uid,r=json.dumps(data.rights)))
    audit(db,request,"probe.grant."+str(pid),user.id,subject=uid,result=",".join(sorted(set(data.rights))) or "withdraw")
    db.commit()


@router.put("/probes/{pid}/rule",status_code=204)
def configure(pid:UUID,data:Rule,request:Request,db:DB,user:User):
    p = visible(db,user,pid,"configure")
    if p.active_id or one(db,"SELECT id FROM site_checks WHERE probe_id=:pk AND decision='pending' FOR UPDATE",pk=p.id):
        reject(db,request,409,"site_busy",user.id)
    # 修改规则前不能跳过已经到期但仍未登记的时隙。
    if p.next_at<=utc() and p.last_at is not None:
        reject(db,request,409,"site_busy",user.id)
    db.execute(text("""UPDATE probes SET rule_json=:rule,version=version+1,state='unknown',
        streak=0,since_at=NULL,next_at=:ts WHERE id=:pk"""),
        dict(rule=data.model_dump_json(),ts=utc(),pk=p.id))
    audit(db,request,"probe.rule."+str(pid),user.id)
    db.commit()


def bounds(start,end):
    if any(t and t.tzinfo is None for t in (start,end)):
        fail(422,"timezone_required")
    stop = end.astimezone(timezone.utc).replace(tzinfo=None) if end else utc()
    begin = start.astimezone(timezone.utc).replace(tzinfo=None) if start else stop-timedelta(hours=1)
    if not timedelta(0)<stop-begin<=timedelta(hours=1):
        fail(422,"range_limit")
    return begin,stop


@router.get("/checks")
def checks(pid:UUID,db:DB,user:User,start:datetime|None=None,end:datetime|None=None):
    p = visible(db,user,pid)
    begin,stop = bounds(start,end)
    # 故障记录覆盖首次异常至确认恢复，按同一计划、同版规则的时隙关联。
    # 窗口内的其他检查仍可回看，但不得借当前页面的事件号给它们贴标签。
    rows = db.execute(text("""SELECT c.*, a.id AS incident_id,
        CASE WHEN c.scheduled_at=a.fired_at THEN 'fired'
             WHEN c.scheduled_at=a.recovered_at THEN 'recovered'
             WHEN c.scheduled_at=a.first_at THEN 'first'
             WHEN c.scheduled_at=a.good_at THEN 'good'
             WHEN a.id IS NOT NULL THEN 'during' END AS phase
        FROM site_checks c LEFT JOIN alerts a ON c.probe_id=a.probe_id
          AND c.rule_version=a.rule_version AND c.scheduled_at>=a.first_at
          AND (a.recovered_at IS NULL OR c.scheduled_at<=a.recovered_at)
        WHERE c.probe_id=:pk AND c.scheduled_at>=:begin
        AND c.scheduled_at<:stop ORDER BY c.scheduled_at,c.id LIMIT 1000"""),
        dict(pk=p.id,begin=begin,stop=stop)).mappings().all()
    # 跨窗口的压缩缺口单独提示。相邻窗口合并时同一检查 ID 不会重复计入。
    prior = one(db,"""SELECT scheduled_at,gap_count,period_s FROM site_checks
        WHERE probe_id=:pk AND scheduled_at<:begin ORDER BY scheduled_at DESC,id DESC LIMIT 1""",
        pk=p.id,begin=begin)
    gap_until = None
    if prior and prior.gap_count>1:
        last = prior.scheduled_at+timedelta(seconds=(prior.gap_count-1)*prior.period_s)
        if last>=begin:
            gap_until=stamp(last)
    source,refs = log_reads.history(db,user,p.id,begin,stop)
    items = [dict(id=r.id,scheduled_at=stamp(r.scheduled_at),deadline=stamp(r.deadline),
                  received_at=stamp(r.received_at),decision=r.decision,reason=r.reason,late=r.late,
                  gap_count=r.gap_count,version=r.rule_version,attempts=json.loads(r.attempts or "[]"),
                  incident_id=r.incident_id,phase=r.phase,
                  final_request_id=r.final_request_id,log_ref=refs[r.id].id if r.id in refs else None,
                  upstream_status=refs[r.id].upstream if r.id in refs else None) for r in rows]
    hosts = db.execute(text(HOSTS+""" AND h.id IN
        (SELECT host_id FROM probe_hosts WHERE probe_id=:pk)"""),dict(pk=p.id,**access(user))).mappings()
    return dict(source=source,start=stamp(begin),end=stamp(stop),gap_until=gap_until,items=items,hosts=[host_info(h,utc()) for h in hosts])


@router.get("/alerts")
def alerts(db:DB,user:User,pid:UUID|None=None,before:int=Query(2**63-1,gt=0,le=2**63-1),
           aid:int|None=Query(None,gt=0,le=2**63-1)):
    sql = "SELECT p.id,p.public_id,p.name,p.location"+SCOPE+(" AND p.public_id=:pid" if pid else "")
    rows = db.execute(text(f"""SELECT a.*,p.public_id,p.name,p.location FROM alerts a
        JOIN ({sql}) p ON a.probe_id=p.id WHERE a.id<:before AND (:aid IS NULL OR a.id=:aid)
        ORDER BY a.id DESC LIMIT 51"""),
        dict(before=before,aid=aid,pid=str(pid),**access(user))).mappings().all()
    return dict(items=[dict(id=r.id,pid=r.public_id,name=r.name,location=r.location,
                level=r.level,version=r.rule_version,handling=r.handling,first_at=stamp(r.first_at),
                fired_at=stamp(r.fired_at),good_at=stamp(r.good_at),recovered_at=stamp(r.recovered_at))
                for r in rows[:50]],next_cursor=rows[49].id if len(rows)>50 else None)


def alert(db,user,aid,action="read"):
    a = one(db,"""SELECT p.public_id FROM alerts a JOIN probes p ON p.id=a.probe_id
             WHERE a.id=:pk""",pk=aid)
    if not a:
        fail(404,"not_found")
    visible(db,user,a.public_id,action)


@router.get("/alerts/{aid}")
def detail(aid:Number,db:DB,user:User):
    alert(db,user,aid)
    events = db.execute(text("""SELECT e.action,e.occurred_at,e.note,u.login actor FROM alert_events e
        LEFT JOIN users u ON u.id=e.user_id WHERE e.alert_id=:pk ORDER BY e.id DESC LIMIT 100"""),
        dict(pk=aid)).mappings()
    mail = db.execute(text("""SELECT transition_name,state,attempts,reason FROM notification_outbox
        WHERE alert_id=:pk ORDER BY id"""),dict(pk=aid)).mappings()
    return dict(events=[dict(r,occurred_at=stamp(r.occurred_at)) for r in events],mail=[dict(r) for r in mail])


@router.post("/alerts/{aid}/{action}",status_code=204)
def act(aid:Number,action:Action,data:Comment,request:Request,db:DB,user:User):
    alert(db,user,aid,action)
    row = one(db,"SELECT handling FROM alerts WHERE id=:pk FOR UPDATE",pk=aid)
    if row.handling=="closed" or (action=="ack" and row.handling!="open"):
        reject(db,request,409,"already_handled",user.id)
    if action!="note":
        db.execute(text("UPDATE alerts SET handling=:state WHERE id=:pk"),
                   dict(state="closed" if action=="close" else "acked",pk=aid))
    db.execute(text("""INSERT INTO alert_events(alert_id,action,user_id,note,occurred_at)
        VALUES (:pk,:action,:uid,:note,:ts)"""),dict(pk=aid,action=action,uid=user.id,note=data.note.strip(),ts=utc()))
    audit(db,request,f"alert.{action}.{aid}",user.id)
    db.commit()
