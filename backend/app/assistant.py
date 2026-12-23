"""从已选告警发起离线单问。参数门禁 → 当前授权 → 本地投影 → 引用核对。

日志始终走独立分支，预览和确认重新取证。所有调用均在本机，不导入网络客户端。
"""
import http.client
import time
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field, StrictBool

from . import ai_policy as policy, evidence, function_calling, offline, sites
from .contracts import Contract
from .database import verify_instance
from .diagnosis import TOOLS, Alerts, Checks, Logs, Metrics, Question, Scope
from .management import DB
from .security import audit, fail, new_id, one, reject, stamp, utc

router = APIRouter(prefix="/api/v1/ai")


class Ask(Contract):
    host_id: UUID
    question: str = Field(min_length=1, max_length=360, pattern=r"^[^\x00-\x1f\x7f]+$")
    revision: UUID
    route_text: StrictBool = False


class Decision(Contract):
    agree: StrictBool
    checksum: str = Field(pattern=r"^[a-f0-9]{64}$")


def authorize(db, user, aid, host_id, *, lock=True):
    # 取证阶段使用 READ COMMITTED 普通读。发布与日志审批仍以锁定读串行撤权。
    now = utc()
    row = one(db, """SELECT h.id host,p.id probe FROM users u JOIN sessions s ON s.user_id=u.id
        JOIN alerts a ON a.id=:aid JOIN probes p ON p.id=a.probe_id
        JOIN probe_hosts b ON b.probe_id=p.id JOIN hosts h ON h.id=b.host_id
        LEFT JOIN host_grants g ON g.host_id=h.id AND g.user_id=u.id
        LEFT JOIN probe_grants r ON r.probe_id=p.id AND r.user_id=u.id
        WHERE u.id=:uid AND s.id=:sid AND u.disabled_at IS NULL AND u.role=:role
        AND s.revoked_at IS NULL AND s.expires_at>:now AND s.touched_at>:cutoff
        AND h.public_id=:hid AND h.archived_at IS NULL
        AND (u.role='admin' OR (g.enabled=1 AND JSON_CONTAINS(r.rights,'"read"'))) """ + (" FOR SHARE" if lock else ""),
        uid=user.id, sid=user.sid, role=user.role, aid=aid, hid=str(host_id),
        now=now, cutoff=now-timedelta(minutes=30))
    return row


def log_scope(db, user, probe, host, p, *, lock=True):
    if user.login not in p.settings.senders or not p.binding:
        return None
    source = evidence.source_for(db, user, probe, host, lock=lock)
    if source and source["scope"] == p.binding and source["source"] == p.settings.source:
        return source
    return None


def bounds(alert):
    return alert.fired_at-timedelta(minutes=5), alert.fired_at+timedelta(minutes=5)


def trigger(rows, alert):
    return next((r for r in rows if r["scheduled_at"] == stamp(alert.fired_at)), None)


def fragment(db, alert, probe, source, p):
    begin, end = bounds(alert)
    rows, _ = evidence.checks(db, alert, probe, begin, end, source)
    row = trigger(rows, alert)
    if not row or not row["log"] or not row["final_request_id"]:
        return None
    log = row["log"]
    if log["outcome"] not in ("unique", "candidate"):
        return None
    at = log["at"]
    if at and not stamp(begin) <= at < stamp(end):
        return None
    return dict(model=p.settings.model, revision=str(p.revision), purpose=p.settings.purpose,
                retention="memory-only", source=source["source"], start=stamp(begin), end=stamp(end),
                alert=alert.id, check=row["id"], ref=log["ref"], match=log["outcome"],
                at=at, upstream=log["upstream"],
                status=row["attempts"][-1]["status"] if log["outcome"] == "unique" else None)


def metric_summary(point):
    def value(k):
        return f"{point[k]:.2f}%" if point[k] is not None else "无有效值"
    age = "，读取时已过期" if point["stale"] else ""
    return f"CPU {value('cpu')}，内存 {value('memory')}{age}。"


def metric_fact(point):
    return f"{point['at']} · "+metric_summary(point)


@router.post("/alerts/{aid}/questions")
def ask(aid: sites.Number, data: Ask, request: Request, db: DB, user: sites.User):
    return diagnose(aid, data, request, db, user)


def diagnose(aid, data, request, db, user, progress=None, previous=None, projection=None):
    """单问与会话共用门禁。进度回调只传工具名与状态，提交前不公开证据。"""
    started = time.monotonic()
    p = policy.load()
    if not p.settings.enabled or data.revision != p.revision:
        reject(db, request, 409, "policy_changed", user.id)
    if not data.question.strip():
        fail(422, "invalid_parameters")
    # 认证已完成。结束原事务，仅本轮取证连接切换隔离级别，归还连接池时自动恢复。
    db.commit()
    def begin_read():
        verify_instance(db.connection(execution_options={"isolation_level":"READ COMMITTED"}))
    begin_read()
    bound = authorize(db, user, aid, data.host_id, lock=data.route_text)
    if not bound:
        reject(db, request, 404, "not_found", user.id)
    focus, skip_logs = offline.direction(data.question, previous)
    deadline = started + p.settings.timeout_s
    selected = None
    routing = "offline"
    route_ms = None
    if data.route_text and focus != "change":
        profile = function_calling.profile()
        if not p.routing or not profile or policy.digest(profile.model_dump()) != p.routing:
            reject(db, request, 409, "policy_changed", user.id)
        available = set(TOOLS)
        _, probe, hosts = evidence.context(db, user, aid)
        host = next((h for h in hosts if h.id == bound.host), None)
        if skip_logs or not host or not log_scope(db, user, probe, host, p):
            available.discard("get_logs")
        audit(db, request, "ai.routing."+str(p.revision), user.id, bound.host, "loopback")
        db.commit()
        # 网络等待时释放数据库连接和共享锁。只给已确认的本机协议夹具发送问题。
        before = time.perf_counter()
        try:
            selected = function_calling.select(profile, data.question, min(2, deadline-time.monotonic()), available)
            routing = "loopback"
        except function_calling.InvalidProposal:
            routing = "denied"
        except (OSError, ValueError, http.client.HTTPException):
            routing = "fallback"
        route_ms = round((time.perf_counter()-before)*1000, 2)
        begin_read()
        if authorize(db, user, aid, data.host_id, lock=False) != bound or policy.load().revision != p.revision:
            reject(db, request, 403, "policy_changed", user.id)
        audit(db, request, "ai.routing."+str(p.revision), user.id, bound.host, routing)
        if routing == "denied":
            reject(db, request, 422, "invalid_tool_call", user.id)
    alert, probe, hosts = evidence.context(db, user, aid)
    host = next((h for h in hosts if h.id == bound.host), None)
    if not host:
        fail(404, "not_found")
    begin, end = bounds(alert)
    scope = Scope.model_validate({"from": stamp(begin), "to": stamp(end), "alert_id": aid,
                                 "host_id": data.host_id, "service_id": probe.public_id,
                                 "location": probe.location})
    gate = Question(scope)
    facts, trace, gaps = {}, [], []
    check = payload = status = None
    log_binding = None

    def allowed(_, name):
        return (time.monotonic() < deadline and policy.load().revision == p.revision
                and authorize(db, user, aid, data.host_id, lock=False) == bound)

    def read(current, args):
        nonlocal check, status, payload, log_binding
        # 当前仅支持完整告警窗。不得对提议的更小范围静默执行更宽查询。
        if args.start != current.start or args.end != current.end:
            return "denied"
        if isinstance(args, Checks):
            rows, limited = evidence.checks(db, alert, probe, begin, end, None)
            check = trigger(rows[:args.limit], alert)
            if not check:
                return "empty"
            status = check["attempts"][-1]["status"] if check["attempts"] else None
            result = f"HTTP {status}" if status is not None else "未取得响应码"
            if projection is not None:
                projection[check["ref"]] = f"触发检查：{result}，尝试 {len(check['attempts'])} 次"
            facts[check["ref"]] = f"触发检查 #{check['id']} · {result}，共 {len(check['attempts'])} 次尝试。"
            if limited or len(rows) > args.limit:
                return "truncated"
        elif isinstance(args, Alerts):
            state = f"已确认恢复于 {stamp(alert.recovered_at)}" if alert.recovered_at else "尚未确认恢复"
            if projection is not None:
                projection[f"alert:{aid}"] = "网站告警已确认恢复" if alert.recovered_at else "网站告警尚未确认恢复"
            facts[f"alert:{aid}"] = f"告警 #{aid} 于 {stamp(alert.fired_at)} 触发，{state}。"
        elif isinstance(args, Metrics):
            if args.metrics != ("cpu", "memory"):
                return "denied"
            rows, limited, near = evidence.samples(db, host.id, begin, end, utc(), alert.fired_at)
            if not rows:
                return "empty"
            point = next((r for r in rows if r["ref"] == near), rows[-1])
            if focus=="compare":
                # 只给两侧相邻点各自的原始引用，绝不把事后值伪装成事前状态。
                before = next((r for r in rows if r["ref"]==near),None)
                after = next((r for r in rows if r["at"]>stamp(alert.fired_at)),None)
                for label, row in (("触发前或同时",before),("触发后",after)):
                    if row:
                        if projection is not None:
                            projection[row["ref"]] = label+"："+metric_summary(row)
                        facts[row["ref"]] = label+" · "+metric_fact(row)
                    else:
                        gaps.append(label+"缺少可比较的采样。")
                if limited:
                    return "truncated"
                return "ok" if before or after else "empty"
            if projection is not None:
                label = "触发前或同时" if near else "无临近历史点，仅有窗口采样"
                projection[point["ref"]] = label+"："+metric_summary(point)
            facts[point["ref"]] = metric_fact(point)
            if not near:
                gaps.append("触发时缺少足够接近的历史采样，不能由事后采样倒推当时负载。")
            if point["cpu"] is None or point["memory"] is None or point["stale"]:
                gaps.append("采样不全或已过期，不能判断当前负载。")
            if limited:
                return "truncated"
        elif isinstance(args, Logs):
            source = log_scope(db, user, probe, host, p, lock=False)
            log_binding = source
            if not source or not check or str(args.request_id) != check["final_request_id"]:
                return "denied"
            payload = fragment(db, alert, probe, source, p)
            if not payload:
                return "empty"
        else:
            return "denied"
        return "ok"

    def call(name, raw):
        nonlocal payload
        if progress:
            progress("tool_start", name, None)
        start = time.monotonic()
        observed = time.perf_counter()
        previous = set(facts)
        if start >= deadline:
            result = "timeout"
        elif gate.count >= p.settings.max_tools:
            result = "budget_exhausted"
        else:
            result = gate.apply(name, raw, allowed, read)
        if time.monotonic() >= deadline:
            # 超时不采用本次结果，不能以迟到数据作答。
            facts.clear()
            payload = None
            result = "timeout"
        safe_name = name if name in TOOLS else "unknown"
        trace.append(dict(tool=safe_name, state=result, at=stamp(utc()), version=1,
                          start=stamp(begin), end=stamp(end), refs=sorted(set(facts)-previous),
                          ms=round((time.perf_counter()-observed)*1000, 2), call_id=new_id()))
        audit(db, request, "ai."+safe_name+"."+trace[-1]["call_id"], user.id, host.id, result)
        if progress:
            if authorize(db, user, aid, data.host_id, lock=False) != bound or policy.load().revision != p.revision:
                reject(db, request, 409, "policy_changed", user.id)
            progress("tool_result", safe_name, result)
        if result != "ok":
            gaps.append(safe_name+" · "+{"empty":"无有效记录", "timeout":"超时", "denied":"未获授权",
                        "budget_exhausted":"已达申请上限", "truncated":"结果截断"}.get(result, "不可用"))
        return result

    if focus != "change":
        if routing == "fallback":
            gaps.append("工具选择失败，已回退到本地规则，未重发问题。")
        for name, raw in offline.proposals(scope, focus if selected is None else "incident"):
            if selected is not None and name not in selected:
                continue
            if call(name, raw) in ("budget_exhausted", "timeout"):
                break
        wants_log = not skip_logs and (selected is None or "get_logs" in selected)
        if wants_log and check and not check["final_request_id"]:
            gaps.append("最终请求标识缺失，不能确认同一条入口记录。")
        if wants_log and check and check["final_request_id"] and time.monotonic() < deadline:
            source = log_scope(db, user, probe, host, p, lock=False)
            if source:
                gate.scope = scope.model_copy(update=dict(source_id=source["source"],
                                                         final_request_id=UUID(check["final_request_id"])))
                call("get_logs", offline.log_proposal(gate.scope))
            else:
                gaps.append("未同时取得来源读取权与本次日志使用权，未读取日志。")
                audit(db, request, "ai.logs", user.id, host.id, "denied")
        facts[f"scope:{aid}:{data.host_id}"] = "仅核对告警前后各五分钟，未查询应用日志。"
    try:
        report = offline.checked(offline.analyze(focus, facts.copy(), gaps, status), facts)
    except (ValueError, TimeoutError):
        reject(db, request, 503, "invalid_report", user.id)
    if (authorize(db, user, aid, data.host_id) != bound
            or (log_binding and log_scope(db,user,probe,host,p) != log_binding)
            or policy.load().revision != p.revision):
        reject(db, request, 409, "policy_changed", user.id)
    if time.monotonic() >= deadline:
        payload = None
        for step in trace:
            step["refs"] = []
        report = dict(facts=[], possible=[], unknown=["单问超时，已丢弃取证结果。"], actions=["请使用下方本地联查。"])
    ticket = policy.reserve(user, p, aid, data.host_id, payload) if payload else None
    if payload and not ticket:
        report["unknown"].append("无法创建一次确认，未处理日志。")
    audit(db, request, "ai.ask."+str(p.revision), user.id, host.id, focus)
    db.commit()
    return dict(report=report, trace=trace, ticket=ticket, focus=focus, count=gate.count,
                routing=routing, route_ms=route_ms,
                elapsed_ms=round((time.monotonic()-started)*1000, 2), model=p.settings.model)


def resolve(db, request, user, item, key):
    p = policy.load()
    if item and p.revision == item.revision and p.settings.enabled and time.monotonic() < item.expires:
        bound = authorize(db, user, item.aid, item.host)
        if bound:
            alert, probe, hosts = evidence.context(db, user, item.aid)
            host = next((h for h in hosts if h.id == bound.host), None)
            source = log_scope(db, user, probe, host, p) if host else None
            payload = fragment(db, alert, probe, source, p) if source else None
            if payload and policy.digest(payload) == item.checksum:
                return payload, host.id
    if item:
        policy.claim(key, user, consume=True)
    reject(db, request, 403, "consent_invalid", user.id)


def record(db, request, user, host, payload, checksum, result):
    # 同一 request_id 关联策略、证据与完整摘要，审计中不写问题或片段。
    audit(db, request, "ai.offline-v1."+payload["revision"], user.id, host, result)
    audit(db, request, "ai."+payload["ref"], user.id, host, result)
    audit(db, request, checksum, user.id, host, "ai.payload")


@router.post("/questions/{ticket}/preview")
def preview(ticket: UUID, request: Request, db: DB, user: sites.User):
    key = str(ticket)
    item = policy.claim(key, user)
    payload, host = resolve(db, request, user, item, key)
    with policy.lock:
        if policy.claim(key, user) is not item:
            reject(db, request, 403, "consent_invalid", user.id)
        record(db, request, user, host, payload, item.checksum, "preview")
        db.commit()
        item.previewed = True
        return dict(payload=payload, checksum=item.checksum, seconds=max(0, int(item.expires-time.monotonic())))


@router.post("/questions/{ticket}/decision")
def decide(ticket: UUID, data: Decision, request: Request, db: DB, user: sites.User):
    key = str(ticket)
    item = policy.claim(key, user, consume=True)
    if not item or not item.previewed or data.checksum != item.checksum:
        reject(db, request, 403, "consent_invalid", user.id)
    payload, host = resolve(db, request, user, item, key)
    record(db, request, user, host, payload, item.checksum, "approved" if data.agree else "declined")
    db.commit()
    if not data.agree:
        return dict(state="declined")
    # 同意和交付之间重新读取，避免沿用先前事务的权限或过期的日志判定。
    verify_instance(db.connection())
    payload, host = resolve(db, request, user, item, key)
    with policy.lock:
        if policy.load().revision != item.revision or time.monotonic() >= item.expires:
            reject(db, request, 403, "consent_invalid", user.id)
        text = offline.analyze_log(payload)
        record(db, request, user, host, payload, item.checksum, "processed_offline")
        db.commit()
    return dict(state="processed_offline", fact=dict(ref=payload["ref"], text=text))
