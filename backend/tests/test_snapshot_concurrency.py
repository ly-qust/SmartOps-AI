"""Commit real requests on independent runtime connections in a disposable MySQL only."""
import asyncio
import json
from contextlib import ExitStack
from copy import deepcopy
from datetime import timedelta
from threading import Barrier
from time import perf_counter

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app.main import app
from app.security import digest, issue, new_id, stamp, utc
from tests.test_monitor import fixture_sample


def sample():
    point = fixture_sample()
    point["devices"].append(dict(kind="network", device_key="eth0", quality={},
                                 metrics=dict(rx_bytes=1, tx_bytes=2, rx_bytes_s=0, tx_bytes_s=0)))
    return point


def binding(db):
    """Synthetic VM scope exercises the actual archive outbox branch."""
    now = utc()
    host = db.execute(text("""INSERT INTO hosts(public_id,name,scope,interval_s,created_at)
        VALUES (:id,:name,'vm',15,:now)"""), dict(id=new_id(), name=new_id(), now=now)).lastrowid
    agent = db.execute(text("""INSERT INTO agents(public_id,host_id,hostname,os,version,registered_at)
        VALUES (:id,:host,'synthetic','Linux','0.1.0',:now)"""),
        dict(id=new_id(), host=host, now=now)).lastrowid
    token = issue()
    db.execute(text("UPDATE hosts SET active_agent_id=:agent WHERE id=:host"), dict(agent=agent, host=host))
    db.execute(text("""INSERT INTO agent_credentials(agent_id,token_digest,expires_at)
        VALUES (:agent,:key,:end)"""), dict(agent=agent, key=digest(token), end=now + timedelta(hours=1)))
    return agent, host, {"Authorization": "Bearer " + token}


async def send(headers, point):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="https://localhost") as client:
        return await client.post("/api/v1/agent/snapshots", headers=headers, json=point)


async def race(engine, requests, separate_agents):
    gate = Barrier(len(requests), timeout=5)
    ids, errors, isolation, binding_ms = set(), [], set(), []

    def synchronize(conn, cursor, sql, params, context, many):
        # For the same agent the binding lock must serialize requests. For different
        # agents force both duplicate checks to finish before either INSERT starts.
        marker = "INSERT INTO metric_snapshots" if separate_agents else "FROM agent_credentials c"
        if marker in sql:
            ids.add(conn.connection.driver_connection.thread_id())
            isolation.add(conn.get_isolation_level())
            gate.wait()
        if "FROM agent_credentials c" in sql:
            context.lock_start = perf_counter()

    def timing(conn, cursor, sql, params, context, many):
        if "FROM agent_credentials c" in sql:
            binding_ms.append(round((perf_counter() - context.lock_start) * 1000, 2))

    def record_error(context):
        errors.append(context.original_exception.args[0])

    event.listen(engine, "before_cursor_execute", synchronize)
    event.listen(engine, "after_cursor_execute", timing)
    event.listen(engine, "handle_error", record_error)
    try:
        replies = await asyncio.gather(*(send(auth, payload) for (_, _, auth), payload in requests))
    finally:
        event.remove(engine, "before_cursor_execute", synchronize)
        event.remove(engine, "after_cursor_execute", timing)
        event.remove(engine, "handle_error", record_error)
    statuses = [r.status_code for r in replies]
    print(f"connections={len(ids)} isolation={isolation} binding_ms={binding_ms} "
          f"statuses={statuses} mysql_errors={errors}")
    assert len(ids) == len(requests)
    assert not errors
    assert isolation == {"READ COMMITTED"}
    return replies


def verify_effects(db, agent, host, point, winner, conflicts):
    assert set(winner.json()) == {"batch_id", "received_at", "duplicate"}
    assert winner.json()["duplicate"] is False
    verify_commit(db, agent, host, point, winner.headers["x-request-id"], winner.json(), conflicts)


def verify_commit(db, agent, host, point, request_id, receipt, conflicts):
    params = dict(agent=agent, host=host, batch=point["batch_id"])
    row = db.execute(text("""SELECT id,host_id,received_at,load_1 FROM metric_snapshots
        WHERE agent_id=:agent AND batch_id=:batch"""), params).one()
    assert row.host_id == host and row.load_1 == point["metrics"]["load_1"]
    assert receipt["batch_id"] == point["batch_id"]
    assert receipt["received_at"] == stamp(row.received_at)
    devices = db.execute(text("""SELECT kind,device_key,metrics FROM metric_devices
        WHERE snapshot_id=:pk"""), {"pk": row.id}).all()
    assert len(devices) == len(point["devices"])
    assert {(d.kind, d.device_key): json.loads(d.metrics) for d in devices} == {
        (d["kind"], d["device_key"]): d["metrics"] for d in point["devices"]
    }
    assert db.execute(text("SELECT archive_id FROM archive_queue WHERE snapshot_id=:pk"),
                      {"pk": row.id}).one() == (None,)
    audit = db.execute(text("""SELECT request_id,host_id,result FROM audit_events
        WHERE actor_type='agent' AND actor_id=:agent AND action='snapshot.insert'"""), params).one()
    assert audit == (request_id, host, "ok")
    rejected = db.execute(text("""SELECT request_id FROM audit_events
        WHERE actor_type='agent' AND actor_id=:agent AND result='batch_conflict'"""), params).scalars().all()
    assert sorted(rejected) == sorted(r.headers["x-request-id"] for r in conflicts)


@pytest.fixture
def runtime(isolated_mysql):
    if isolated_mysql is None:
        pytest.skip("commits require --isolated-mysql")
    return isolated_mysql


@pytest.mark.parametrize("iteration", range(5))
@pytest.mark.parametrize("case", ["separate", "equivalent", "conflict"])
def test_concurrent_snapshots(runtime, case, iteration):
    engine = runtime
    with engine.begin() as db:
        assert db.scalar(text("SELECT CURRENT_USER()")) == "smartops_app@%"
        if iteration == 0:
            print(db.execute(text("SELECT VERSION(), @@transaction_isolation")).one())
        first = binding(db)
        other = binding(db) if case == "separate" else first
    point = sample()
    second = deepcopy(point)
    second["devices"].reverse()
    if case != "equivalent":
        second["metrics"]["load_1"] = 2
        second["devices"][0]["metrics"]["rx_bytes"] = 99
    requests = [(first, point), (other, second)]
    if case == "equivalent":
        requests.append((first, deepcopy(point)))
    replies = asyncio.run(race(engine, requests, case == "separate"))
    expected = {"separate": [201, 201], "equivalent": [200, 200, 201], "conflict": [201, 409]}
    assert sorted(r.status_code for r in replies) == expected[case]
    conflicts = [r for r in replies if r.status_code == 409]
    for rejected in conflicts:
        assert rejected.json()["error"]["code"] == "batch_conflict"
    with engine.connect() as db:
        for ((agent, host, _), payload), reply in zip(requests, replies, strict=True):
            if reply.status_code == 201:
                verify_effects(db, agent, host, payload, reply, conflicts)
            elif reply.status_code == 200:
                winner = next(r for r in replies if r.status_code == 201)
                assert reply.json() == {**winner.json(), "duplicate": True}
    assert engine.pool.checkedout() == 0
    with ExitStack() as stack:
        connections = [stack.enter_context(engine.connect()) for _ in range(engine.pool.size())]
        assert {c.get_isolation_level() for c in connections} == {"REPEATABLE READ"}


def test_exhausted_pool_then_retry(runtime):
    with runtime.begin() as db:
        agent, host, headers = binding(db)
    point = sample()

    with ExitStack() as stack:
        for _ in range(runtime.pool.size()):
            stack.enter_context(runtime.connect())
        start = perf_counter()
        unavailable = asyncio.run(send(headers, point))
        print(f"pool_wait_s={perf_counter() - start:.2f}")
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "storage_unavailable"
    winner = asyncio.run(send(headers, point))
    assert winner.status_code == 201
    replay = asyncio.run(send(headers, point))
    assert replay.status_code == 200 and replay.json() == {**winner.json(), "duplicate": True}
    with runtime.connect() as db:
        verify_effects(db, agent, host, point, winner, [])
    assert runtime.pool.checkedout() == 0


def test_competing_retry_after_first_writer_rolls_back(runtime):
    with runtime.begin() as db:
        identity = binding(db)
    point = sample()
    interrupted = []

    def fail_first(conn, cursor, sql, params, context, many):
        # Same binding: only the lock holder can reach this point.
        if "INSERT INTO archive_queue" in sql and not interrupted:
            interrupted.append(conn.connection.driver_connection.thread_id())
            raise OperationalError("injected before outbox", {}, Exception("test rollback"))

    event.listen(runtime, "before_cursor_execute", fail_first)
    try:
        replies = asyncio.run(race(runtime, [(identity, point), (identity, point)], False))
    finally:
        event.remove(runtime, "before_cursor_execute", fail_first)
    assert len(interrupted) == 1
    assert sorted(r.status_code for r in replies) == [201, 503]
    failed = next(r for r in replies if r.status_code == 503)
    assert failed.json()["error"]["code"] == "storage_unavailable"
    assert "received_at" not in failed.json()
    winner = next(r for r in replies if r.status_code == 201)
    with runtime.connect() as db:
        verify_effects(db, *identity[:2], point, winner, [])
    assert runtime.pool.checkedout() == 0


def test_invalid_token_cannot_read_receipt_during_replay(runtime):
    with runtime.begin() as db:
        identity = binding(db)
    point = sample()

    winner = asyncio.run(send(identity[2], point))
    assert winner.status_code == 201
    invalid = (*identity[:2], {"Authorization": "Bearer " + issue()})
    replay, denied = asyncio.run(race(runtime, [(identity, point), (invalid, point)], False))
    assert replay.status_code == 200 and replay.json() == {**winner.json(), "duplicate": True}
    assert denied.status_code == 401 and denied.json()["error"]["code"] == "invalid_agent"
    assert not {"received_at", "batch_id", "duplicate"} & denied.json().keys()
    with runtime.connect() as db:
        verify_effects(db, *identity[:2], point, winner, [])
    assert runtime.pool.checkedout() == 0
