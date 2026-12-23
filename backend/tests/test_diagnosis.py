"""合成单问回放，仅测进程内校验和日志关联。不连接数据库、Agent 或模型。"""
import json
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.diagnosis import Logs, Metrics, Question, Scope
from app.log_reads import Result, correlate

WINDOW = {"from": "2026-01-01T12:00:00Z", "to": "2026-01-01T12:10:00Z"}
SERVICE, HOST, FINAL = [str(UUID(int=i)) for i in range(1, 4)]
CONTEXT = dict(WINDOW, alert_id=1, service_id=SERVICE, host_id=HOST,
               location="lab", source_id="edge", final_request_id=FINAL)
SCOPE = Scope(**CONTEXT)
ALERT = dict(WINDOW, service_id=SERVICE)
CHECK = dict(ALERT, limit=200)
METRIC = dict(WINDOW, metrics=["memory", "cpu"])
LOG = dict(WINDOW, source_id="edge", request_id=FINAL, limit=50)


def encode(args):
    return json.dumps(args).encode()


def allow(scope, name):
    return scope == SCOPE


def forbidden(*args):
    pytest.fail("unexpected callback")


def test_replay():
    # 前三种工具仅回放状态。第四种走 M2 的真实纯函数，输入是合成的入口记录。
    row = SimpleNamespace(scheduled_at=SCOPE.start.replace(tzinfo=None),
                          deadline=SCOPE.end.replace(tzinfo=None), final_request_id=FINAL,
                          attempts=json.dumps([dict(request_id=FINAL, status=503)]))
    result = Result(lease_id=UUID(int=4), observed_at=SCOPE.end, status="ok",
                    entries=[dict(source="edge", request_id=FINAL, at=SCOPE.start,
                                  status=503, upstream=502)])
    calls = []

    def read(scope, args):
        calls.append(args)
        if isinstance(args, Logs):
            kind, _, proof = correlate(row, {"source": args.source_id}, result)
            assert kind == "unique" and proof.request_id == scope.final_request_id
        if isinstance(args, Metrics) and len(calls) == 3:
            return "empty"
        return "ok"

    question = Question(SCOPE)
    timings = []
    steps = [("get_alerts", ALERT), ("get_service_checks", CHECK),
             ("get_metrics_history", METRIC), ("get_metrics_history", METRIC),
             ("get_logs", LOG)]
    inputs = [(name, encode(args)) for name, args in steps]
    start = perf_counter_ns()
    for name, raw in inputs:
        before = perf_counter_ns()
        status = question.apply(name, raw, allow, read)
        timings.append((name, status, perf_counter_ns() - before))
    elapsed = perf_counter_ns() - start
    assert question.count == len(calls) == 5
    assert [s for _, s, _ in timings] == ["ok", "ok", "empty", "ok", "ok"]
    print("local_ns", timings, "replay_ns", elapsed)


@pytest.mark.parametrize("name,args", [
    ("restart", {}), ("get_host_info", {}), ("get_alerts", dict(ALERT, service_id=HOST)),
    ("get_alerts", dict(ALERT, host_id=HOST)), ("get_alerts", dict(ALERT, **{"from": WINDOW["to"]})),
    ("get_alerts", dict(ALERT, to="2026-01-01T12:10:00.000001Z")),
    ("get_alerts", dict(ALERT, to="2026-01-01T12:09:00")),
    ("get_alerts", dict(ALERT, to="0001-01-01T00:00:00+01:00")),
    ("get_service_checks", dict(CHECK, url="invalid")), ("get_service_checks", dict(CHECK, limit=True)),
    ("get_service_checks", dict(CHECK, limit=201)), ("get_service_checks", dict(CHECK, limit="1")),
    ("get_metrics_history", dict(METRIC, metrics=["cpu", "cpu"])),
    ("get_metrics_history", dict(METRIC, metrics=["disk"])),
    ("get_logs", dict(LOG, request_id=HOST)), ("get_logs", dict(LOG, source_id="other")),
    ("get_logs", dict(LOG, limit=51)), ("get_logs", dict(LOG, path="invalid")),
])
def test_denied_before_access(name, args):
    q = Question(SCOPE)
    assert q.apply(name, encode(args), forbidden, forbidden) == "denied"
    assert q.count == 1


def test_limits_and_malformed_input():
    with pytest.raises(ValidationError):
        Scope(**dict(CONTEXT, to="2026-01-01T13:00:01Z"))
    q = Question(Scope(**dict(CONTEXT, to="2026-01-01T13:00:00Z")))
    assert q.apply("get_logs", encode(dict(LOG, to="2026-01-01T12:10:01Z")),
                   forbidden, forbidden) == "denied"
    for raw in (b"[]", b"\xff", b"[" * 2000, b" " * 4097 + encode(CHECK),
                b'{"limit":0,' + encode(CHECK)[1:]):
        assert Question(SCOPE).apply("get_service_checks", raw, forbidden, forbidden) == "denied"


def test_missing_binding_and_timeout():
    for field in ("source_id", "final_request_id"):
        q = Question(Scope(**dict(CONTEXT, **{field: None})))
        assert q.apply("get_logs", encode(LOG), forbidden, forbidden) == "denied"

    def timeout(*args):
        raise TimeoutError

    q = Question(SCOPE)
    assert q.apply("get_alerts", encode(ALERT), timeout, forbidden) == "timeout"
    assert q.apply("get_logs", encode(LOG), allow, timeout) == "timeout"
    assert q.apply("get_logs", encode(LOG), forbidden, forbidden) == "denied"
    assert q.count == 3


def test_equivalent_offsets_and_invalid_retry():
    q = Question(SCOPE)
    raw = encode(dict(ALERT, to="2026-01-01T20:10:00+08:00"))
    assert q.apply("get_alerts", raw, allow, lambda *_: "empty") == "empty"
    assert q.apply("get_alerts", encode(ALERT), allow, lambda *_: "ok") == "ok"
    assert q.apply("get_logs", b"{}", forbidden, forbidden) == "denied"
    assert q.apply("get_logs", encode(LOG), forbidden, forbidden) == "denied"


def test_revocation_budget_and_isolation():
    q = Question(SCOPE)
    raw = encode(LOG)
    assert q.apply("get_logs", raw, allow, lambda *_: "empty") == "empty"
    assert q.apply("get_logs", raw, lambda *_: False, forbidden) == "denied"
    assert q.apply("get_logs", raw, forbidden, forbidden) == "denied"
    for _ in range(3):
        assert q.apply("unknown", b"{}", forbidden, forbidden) == "denied"
    assert q.apply("get_alerts", encode(ALERT), forbidden, forbidden) == "budget_exhausted"
    assert q.count == 6
    assert Question(SCOPE).apply("get_logs", raw, allow, lambda *_: "ok") == "ok"


def test_only_one_same_scope_retry():
    q = Question(SCOPE)
    for name, data in [("get_alerts", ALERT), ("get_logs", LOG), ("get_alerts", ALERT)]:
        assert q.apply(name, encode(data), allow, lambda *_: "empty") == "empty"
    assert q.apply("get_logs", encode(LOG), forbidden, forbidden) == "denied"
    q = Question(SCOPE)
    assert q.apply("get_logs", encode(LOG), allow, lambda *_: "empty") == "empty"
    assert q.apply("get_logs", encode(dict(LOG, limit=1)), forbidden, forbidden) == "denied"


@pytest.mark.parametrize("outcome", ["timeout", "denied", "truncated", "ok", "untrusted"])
def test_terminal(outcome):
    q = Question(SCOPE)
    status = q.apply("get_alerts", encode(ALERT), allow, lambda *_: outcome)
    assert status == ("failed" if outcome == "untrusted" else outcome)
    assert q.apply("get_alerts", encode(ALERT), forbidden, forbidden) == "denied"
