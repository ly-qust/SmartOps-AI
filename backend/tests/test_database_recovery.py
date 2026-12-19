"""Explicitly gated fault injection. Real MySQL and ASGI, in-process HTTP transport."""
import asyncio
import json
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pymysql
import pytest
from sqlalchemy import event, text

from app.main import app
from tests.test_snapshot_concurrency import binding, sample, send, verify_commit


@pytest.fixture
def lab(fault_db, monkeypatch):
    engine, cid, docker = fault_db
    # Use the existing Agent environment for psutil without changing backend dependencies.
    agent = Path(__file__).resolve().parents[2] / "agent"
    site = "Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages"
    monkeypatch.setattr(sys, "path", [str(agent), *sys.path, str(agent / ".venv" / site)])
    from smartops_agent.transport import Reporter

    with engine.begin() as db:
        agent_id, host, headers = binding(db)
    state = Mock()
    state.read_text.return_value = json.dumps({"interval_s": 15, "seq": 0,
                                              "token": headers["Authorization"].split()[1]})
    replies, payloads, durations = [], [], []

    def forward(request):
        payloads.append(request.content)
        start = monotonic()
        result = asyncio.run(send({"Authorization": request.headers["Authorization"]}, json.loads(request.content)))
        durations.append(monotonic() - start)
        if result.status_code == 503:
            print(f"API 503 after {durations[-1]:.2f}s")
        replies.append(result)
        return httpx.Response(result.status_code, content=result.content, headers=result.headers)

    with httpx.Client(base_url="https://test.invalid/api/v1/", transport=httpx.MockTransport(forward)) as http:
        reporter = Reporter(http, state)
        yield SimpleNamespace(engine=engine, cid=cid, docker=docker, agent=agent_id, host=host,
                              reporter=reporter, point=sample(), replies=replies, payloads=payloads,
                              durations=durations)
    assert engine.pool.checkedout() == 0


def deliver(lab, point):
    lab.reporter.enqueue(point)
    lab.reporter.send_snapshot(*lab.reporter.pending.get(timeout=0))


def verify(lab, point, first, confirmed):
    with lab.engine.connect() as db:
        verify_commit(db, lab.agent, lab.host, point, first.headers["x-request-id"], confirmed.json(), [])


def table_counts(engine):
    with engine.connect() as db:
        return tuple(db.scalar(text(f"SELECT COUNT(*) FROM {name}")) for name in (
            "metric_snapshots", "metric_devices", "archive_queue", "audit_events"))


@pytest.mark.parametrize("phase", ["after_devices", "before_commit", "commit_ack", "http_ack"])
def test_recovery(lab, phase, monkeypatch):
    engine = lab.engine
    before = table_counts(engine)
    faults = []

    def disconnect(conn):
        target = conn.connection.driver_connection.thread_id()
        with engine.connect() as other:
            other.connection.driver_connection.kill(target)
        faults.append(phase)

    def after_sql(conn, cursor, sql, params, context, many):
        if not faults and phase == "after_devices" and "INSERT INTO metric_devices" in sql:
            disconnect(conn)

    def before_commit(conn):
        if not faults and phase == "before_commit":
            disconnect(conn)

    commit = engine.dialect.do_commit

    def lose_commit_reply(connection):
        commit(connection)
        if not faults:
            faults.append(phase)
            # Real commit, simulated DBAPI failure before SQLAlchemy learns the result.
            raise pymysql.err.OperationalError(2013, "test: lost commit reply")

    if phase == "commit_ack":
        monkeypatch.setattr(engine.dialect, "do_commit", lose_commit_reply)
    post = lab.reporter.http.post

    def lose_http_reply(*args, **kwargs):
        result = post(*args, **kwargs)
        if not faults:
            faults.append(phase)
            raise httpx.ReadTimeout("test: lost API reply")
        return result

    if phase == "http_ack":
        monkeypatch.setattr(lab.reporter.http, "post", lose_http_reply)
    committed = phase in ("commit_ack", "http_ack")
    observed = []
    wait = lab.reporter.stop.wait

    def check_before_retry(seconds):
        observed.append(tuple(a - b for a, b in zip(table_counts(engine), before)))
        return wait(seconds)

    monkeypatch.setattr(lab.reporter.stop, "wait", check_before_retry)
    event.listen(engine, "after_cursor_execute", after_sql)
    event.listen(engine, "commit", before_commit)
    try:
        deliver(lab, lab.point)
    finally:
        event.remove(engine, "after_cursor_execute", after_sql)
        event.remove(engine, "commit", before_commit)
    code = lab.reporter.finish()
    statuses = [r.status_code for r in lab.replies]
    print(phase, statuses, "before retry", observed, "exit", code)
    assert faults == [phase]
    assert observed == ([(1, 2, 1, 1)] if committed else [(0, 0, 0, 0)])
    assert statuses == [201 if phase == "http_ack" else 503, 200 if committed else 201]
    first, final = lab.replies
    if first.status_code == 503:
        assert first.json()["error"]["code"] == "storage_unavailable"
        assert "received_at" not in first.json()
    assert final.json()["duplicate"] is committed
    assert len(set(lab.payloads)) == 1 and lab.reporter.delivery.attempts == 2
    assert code == 0 and lab.reporter.delivery.confirmed == 1
    assert lab.reporter.delivery.duplicates == int(committed)
    verify(lab, lab.point, first if committed else final, final)


@contextmanager
def paused(lab):
    lab.docker("pause", lab.cid)
    try:
        yield
    finally:
        lab.docker("unpause", lab.cid)


async def health():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="https://localhost") as client:
        return [(await client.get("/health/" + path)).status_code for path in ("live", "ready")]


def test_recover_within_retry_budget(lab, monkeypatch):
    # Resume only after the first request has returned an actual dependency error.
    wait = lab.reporter.stop.wait

    def restore(seconds):
        if len(lab.replies) == 1:
            outage.close()
        return wait(seconds)

    monkeypatch.setattr(lab.reporter.stop, "wait", restore)
    with ExitStack() as outage:
        outage.enter_context(paused(lab))
        assert asyncio.run(health()) == [200, 503]
        deliver(lab, lab.point)
    assert asyncio.run(health()) == [200, 200]
    assert [r.status_code for r in lab.replies] == [503, 201]
    assert lab.reporter.finish() == 0 and len(set(lab.payloads)) == 1
    verify(lab, lab.point, lab.replies[1], lab.replies[1])


def test_all_http_replies_lost_despite_commit(lab, monkeypatch):
    post = lab.reporter.http.post

    def lose_reply(*args, **kwargs):
        post(*args, **kwargs)
        raise httpx.ReadTimeout("test: lost API reply")

    monkeypatch.setattr(lab.reporter.http, "post", lose_reply)
    deliver(lab, lab.point)
    assert lab.reporter.finish() == 3
    assert lab.reporter.delivery.unknown == 1 and lab.reporter.delivery.confirmed == 0
    assert [r.status_code for r in lab.replies] == [201, 200, 200, 200]
    assert len(set(lab.payloads)) == 1
    first = lab.replies[0]
    for reply in lab.replies[1:]:
        assert reply.json() == {**first.json(), "duplicate": True}
    verify(lab, lab.point, first, first)


def test_outage_exceeds_retry_budget(lab):
    deliver(lab, lab.point)
    failed = sample()
    with paused(lab):
        deliver(lab, failed)
    code = lab.reporter.finish()
    stats = lab.reporter.delivery
    print("outage", [r.status_code for r in lab.replies], "exit", code)
    assert [r.status_code for r in lab.replies] == [201, 503, 503, 503, 503]
    assert max(lab.durations[1:]) < 5, "outage response exceeded Agent read timeout"
    assert code == 3 and stats.confirmed == stats.unknown == 1
    assert stats.sampled == 2 and stats.attempts == 5 and len(set(lab.payloads[1:])) == 1
    with lab.engine.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM metric_snapshots WHERE agent_id=:id"),
                         {"id": lab.agent}) == 1
    verify(lab, lab.point, lab.replies[0], lab.replies[0])
