"""网站告警本地联查。仅投影已保存的事实，不派发任务，不访问模型。

上下文只枚举有权的绑定。选定主机后每次从告警重建窗口和授权，
引用只能指向这次仍可见的记录，不能用客户端 ID 扩大查询范围。
"""
import json
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import text

from . import log_reads, sites
from .database import verify_instance
from .management import DB
from .queries import VISIBLE, access
from .security import fail, one, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")


def context(db, user, aid):
    alert = one(db, """SELECT a.*,p.public_id FROM alerts a JOIN probes p ON p.id=a.probe_id
        WHERE a.id=:aid""", aid=aid)
    if not alert:
        fail(404, "not_found")
    probe = sites.visible(db, user, alert.public_id)
    hosts = db.execute(text("SELECT h.id,h.public_id,h.name" + VISIBLE + """
        AND h.archived_at IS NULL AND h.id IN
        (SELECT host_id FROM probe_hosts WHERE probe_id=:pid) ORDER BY h.id"""),
        dict(pid=probe.id, **access(user))).mappings().all()
    return alert, probe, hosts


def samples(db, host, begin, end, now, fired):
    rows = db.execute(text("""SELECT id,batch_id,sampled_at,interval_s,cpu_pct,mem_pct,quality
        FROM metric_snapshots WHERE host_id=:host AND sampled_at>=:begin AND sampled_at<:end
        ORDER BY sampled_at,id LIMIT 1001"""), dict(host=host, begin=begin, end=end)).mappings().all()
    points = []
    previous = None
    for row in rows[:1000]:
        quality = json.loads(row.quality)
        if row.sampled_at <= fired:
            previous = row
        points.append(dict(ref=f"metric:{row.id}", batch=row.batch_id, at=stamp(row.sampled_at),
                           interval=row.interval_s, stale=now-row.sampled_at > timedelta(seconds=3*row.interval_s),
                           cpu=row.cpu_pct, memory=row.mem_pct, cpu_quality=quality.get("cpu_pct", "valid"),
                           memory_quality=quality.get("mem_pct", "valid")))
    # 触发后才采到的点不能倒推故障发生时的资源状态。
    near = None
    if previous and fired-previous.sampled_at <= timedelta(seconds=3*previous.interval_s):
        near = f"metric:{previous.id}"
    return points, len(rows) > 1000, near


def source_for(db, user, probe, host, *, lock=True):
    scope = log_reads.authorize(db, user.id, user.sid, lock=lock)
    if scope and scope["probe"] == probe.id and scope["host"] == host.id:
        return scope
    return None


def checks(db, alert, probe, begin, end, scope):
    # 与网站时间线一致，只归属同一位置、规则版本及故障段。取最新已完成核对，
    # 后续冲突或失败不能继续展示旧的唯一命中。没有来源权时不读日志表。
    log_fields = ""
    join = ""
    params = dict(pid=probe.id, location=probe.location, version=alert.rule_version,
                  begin=max(begin, alert.first_at), end=end, recovered=alert.recovered_at)
    if scope:
        log_fields = ",l.id log_id,l.outcome,l.upstream,l.matched_at"
        join = """ LEFT JOIN log_reads l ON l.id=(SELECT r.id FROM log_reads r
            WHERE r.check_id=c.id AND r.scope=:scope AND r.state IN ('succeeded','failed')
            ORDER BY r.completed_at DESC,r.id DESC LIMIT 1)"""
        params["scope"] = scope["scope"]
    rows = db.execute(text("""SELECT c.id,c.scheduled_at,c.attempts,c.final_request_id,
        c.decision,c.reason,c.late,c.gap_count""" + log_fields + " FROM site_checks c" + join + """
        WHERE c.probe_id=:pid AND c.location=:location AND c.rule_version=:version
        AND c.scheduled_at>=:begin AND c.scheduled_at<:end
        AND (:recovered IS NULL OR c.scheduled_at<=:recovered)
        ORDER BY c.scheduled_at,c.id LIMIT 201"""), params).mappings().all()
    items = []
    for row in rows[:200]:
        log = None
        if scope and row.log_id:
            exact = row.outcome == "unique"
            log = dict(ref="log:"+row.log_id, outcome=row.outcome,
                       at=stamp(row.matched_at) if exact else None,
                       upstream=row.upstream if exact else None)
        items.append(dict(id=row.id, ref=f"check:{row.id}", scheduled_at=stamp(row.scheduled_at),
                          decision=row.decision, reason=row.reason, gap_count=row.gap_count,
                          attempts=json.loads(row.attempts or "[]"), late=row.late,
                          final_request_id=row.final_request_id, log=log))
    return items, len(rows) > 200


@router.get("/alerts/{aid}/evidence")
def evidence(aid: sites.Number, request: Request, db: DB, user: sites.User,
             host_id: UUID | None = None, ref: str | None = Query(None, max_length=64)):
    if any(k not in {"host_id", "ref"} or len(request.query_params.getlist(k)) != 1
           for k in request.query_params):
        fail(422, "invalid_parameters")
    alert, probe, hosts = context(db, user, aid)
    begin = alert.fired_at - timedelta(minutes=5)
    end = alert.fired_at + timedelta(minutes=5)
    result = dict(id=aid, name=probe.name, pid=probe.public_id, location=probe.location,
                  version=alert.rule_version, fired=stamp(alert.fired_at), first=stamp(alert.first_at),
                  recovered=stamp(alert.recovered_at), start=stamp(begin), end=stamp(end),
                  hosts=[dict(id=h.public_id, name=h.name) for h in hosts])
    if host_id is None:
        if ref is not None:
            fail(422, "host_required")
        return result
    host = next((h for h in hosts if h.public_id == str(host_id)), None)
    if not host:
        fail(404, "not_found")
    # 历史采样不需要日志来源锁，避免阻塞同账号撤权与策略写入。
    now = utc()
    points, truncated, near = samples(db, host.id, begin, end, now, alert.fired_at)
    scope = source_for(db, user, probe, host)
    records, limited = checks(db, alert, probe, begin, end, scope)
    # 专用 GET 事务没有业务写入。结束一致性快照并释放来源锁，再按新快照核权，
    # 防止取样期间已提交的撤权被 MySQL 的可重复读隐藏。
    db.rollback()
    verify_instance(db.connection())
    current = session_user(request, db)
    if current.id != user.id or current.sid != user.sid or current.role != user.role:
        fail(404, "not_found")
    _, current_probe, current_hosts = context(db, current, aid)
    if (current_probe.id != probe.id or current_probe.location != probe.location
            or current_hosts != hosts or (scope and source_for(db, current, current_probe, host) != scope)):
        fail(404, "not_found")
    # 不把旧来源的引用解析成当前来源。每次回查以当前可见集合为准。
    refs = {r["ref"] for r in records + points}
    refs.update(r["log"]["ref"] for r in records if r["log"])
    refs.update((f"alert:{aid}", f"scope:{aid}:{host_id}"))
    if ref is not None and ref not in refs:
        fail(404, "not_found")
    return dict(**result, at=stamp(now), host_id=str(host_id), checks=records,
                checks_limited=limited, samples=points, samples_limited=truncated, near=near,
                source=scope["source"] if scope else None, verified=ref)
