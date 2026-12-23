"""确定性离线适配器。只产生工具提议、引用选择与排查建议，不执行查询或访问网络。"""
import json

from pydantic import Field

from .contracts import Contract


class Report(Contract):
    facts: list[str] = Field(max_length=12)
    possible: list[str]
    unknown: list[str]
    actions: list[str]


def intent(question):
    """仅处理当前告警的三个排查方向。任何输入都不能产生变更工具。"""
    text = question.lower()
    if any(k in text for k in ("重启", "删除", "执行命令", "停服", "restart", "reboot", "sudo")):
        return "change"
    if text.strip().rstrip("？?。") in ("恢复了吗","告警恢复了吗","现在恢复了吗","恢复时间呢","查看当前告警的恢复状态"):
        return "recovery"
    if text.strip().rstrip("？?。") in ("对比告警前后负载","对比告警前后","前后有变化吗","对比一下"):
        return "compare"
    if any(k in text for k in ("cpu", "内存", "负载", "资源")):
        return "resources"
    if any(k in text for k in ("日志", "上游", "入口")):
        return "entry"
    return "incident"


def direction(question, previous=None):
    """只继承上轮方向及缩小范围的约束，不继承任何同意、片段、引用或主机。"""
    if previous and question.strip().rstrip("？?。") in ("再查一次","然后呢","下一步呢","有什么建议","现在呢"):
        return previous
    focus = intent(question)
    skip = focus in ("resources","compare","recovery") or any(
        word in question for word in ("不要读","不查日志","不看日志","不要查日志","不使用日志","不读日志","不要日志","禁止日志"))
    return focus, skip


def proposals(scope, focus):
    """分步产生请求。仅用后端绑定的站点和时窗，后续日志请求由最终检查标识约束。"""
    window = {"from": scope.start.isoformat(), "to": scope.end.isoformat()}
    site = dict(window, service_id=str(scope.service_id))
    yield "get_alerts", json.dumps(site).encode()
    if focus=="recovery":
        return
    yield "get_service_checks", json.dumps(dict(site, limit=200)).encode()
    if focus != "entry":
        yield "get_metrics_history", json.dumps(dict(window, metrics=["cpu", "memory"])).encode()


def log_proposal(scope):
    return json.dumps({"from": scope.start.isoformat(), "to": scope.end.isoformat(),
                       "source_id": scope.source_id, "request_id": str(scope.final_request_id),
                       "limit": 1}).encode()


def analyze(focus, facts, gaps, status):
    # 事实文本由可信投影生成。适配器只能选择已有引用，不能编造数值和来源。
    possible, actions = [], []
    if focus == "change":
        actions.append("只支持读取。没有执行变更或创建任务，请由值班人核实处置方案。")
    elif focus=="recovery":
        actions.append("以告警的恢复判定为准，另查最新检查确认当前可用性。")
    elif focus=="compare":
        actions.append("对照告警前后相邻的原始采样。两点差异不能证明因果关系，请核对持续时间与应用日志。")
    elif focus == "resources":
        actions.append("对照告警前后的连续采样，检查负载变化是否早于故障。")
    elif status is not None and 500 <= status < 600:
        possible.append("服务端链路可能异常，单凭响应码无法区分入口与上游。")
        actions.append("按最终请求标识核对入口记录，再由有权限的人员检查对应应用日志。")
    elif status is not None and 400 <= status < 500:
        actions.append("核对探测路径、访问策略与允许的响应码。")
    else:
        actions.append("先核对触发检查的逐次结果和超时，再对照同一时窗的服务状态。")
    return Report(facts=list(facts), possible=possible, unknown=gaps, actions=actions)


def analyze_log(fragment):
    """只有一次同意后的脱敏字段可以进入这里。不保留历史，不读取原文。"""
    if fragment["match"] != "unique":
        return "无法确认同一请求，不能推断上游状态。"
    if fragment["upstream"] is None:
        return "入口记录与最终请求唯一匹配，没有上游状态证据。"
    return f"入口记录与最终请求唯一匹配，上游响应码 {fragment['upstream']}。"


def checked(report, facts):
    if len(set(report.facts)) != len(report.facts) or any(ref not in facts for ref in report.facts):
        raise ValueError("unknown_evidence")
    return dict(facts=[dict(ref=ref, text=facts[ref]) for ref in report.facts],
                possible=report.possible, unknown=report.unknown, actions=report.actions)
