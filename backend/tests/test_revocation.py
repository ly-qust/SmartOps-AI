"""Two real runtime transactions, synchronized by observed InnoDB lock waits."""
import asyncio
from datetime import timedelta
from threading import Event
from time import monotonic

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from app.database import connect_engine, verify_instance
from app.main import app
from app.security import PASSWORDS, issue, new_id, stamp, utc
from tests.test_monitor import sign_in
from tests.test_snapshot_concurrency import binding, sample, verify_effects


@pytest.fixture(scope="module")
def admin_session(isolated_mysql):
    if isolated_mysql is None:
        pytest.skip("requires --isolated-mysql")
    account = dict(login=new_id(), password=issue())
    engine = connect_engine(migration=True)
    try:
        with engine.begin() as db:
            verify_instance(db)
            admin_id = db.execute(text("""INSERT INTO users(login,password_hash,role)
                VALUES (:name,:hashed,'admin')"""),
                dict(name=account["login"], hashed=PASSWORDS.hash(account["password"]))).lastrowid
    finally:
        engine.dispose()

    async def login():
        # 将共享管理员夹具作为独立测试客户端，不与普通登录用例共用源地址限流桶。
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=("127.0.0.11",4321)),
                                     base_url="https://localhost/api/v1/",
                                     headers={"Origin": "https://127.0.0.1:15173"}) as client:
            await sign_in(client, account)
            return admin_id, client.cookies, client.headers

    return asyncio.run(login())


async def post(path, body=None, headers=None, cookies=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), cookies=cookies,
                                 base_url="https://localhost/api/v1/") as client:
        return await client.post(path, headers=headers, json=body)


@pytest.mark.parametrize("expires", [True, False], ids=["expired-under-lock", "concurrent-single-use"])
def test_enrollment_under_host_lock(isolated_mysql, admin_session, lock_waits, monkeypatch, expires):
    """Wait for both contenders on the same host. Advance only the registration clock if requested."""
    from app import identity

    _, cookies, headers = admin_session
    created = asyncio.run(post("hosts", {"name": new_id(), "scope": "vm"}, headers, cookies))
    assert created.status_code == 201
    host = created.json()["id"]
    ticket = asyncio.run(post(f"hosts/{host}/enrollments", headers=headers, cookies=cookies))
    assert ticket.status_code == 201
    enrollment = {"Authorization": "Enrollment " + ticket.json()["enrollment"]}
    data = {"hostname": "fixture", "os": "Linux", "version": "0.1.0"}

    async def register():
        with isolated_mysql.begin() as owner:
            pk = owner.scalar(text("SELECT id FROM hosts WHERE public_id=:pid FOR UPDATE"), {"pid": host})
            owner_id = owner.connection.driver_connection.thread_id()
            tasks = [asyncio.create_task(post("agents/register", data, enrollment)) for _ in range(2)]
            deadline = monotonic() + 1.5
            while monotonic() < deadline:
                waits = await asyncio.to_thread(lock_waits)
                if len({waiter for waiter, blocker in waits if blocker == owner_id}) == 2:
                    break
            else:
                pytest.fail("No host row wait observed")
            if expires:
                monkeypatch.setattr(identity, "utc", lambda: utc() + timedelta(minutes=11))
        return pk, await asyncio.gather(*tasks)

    pk, results = asyncio.run(register())
    assert sorted(r.status_code for r in results) == ([401, 401] if expires else [201, 401])
    with isolated_mysql.connect() as conn:
        for sql in ("SELECT active_agent_id FROM hosts WHERE id=:pk",
                    "SELECT used_at FROM enrollments WHERE host_id=:pk"):
            assert (conn.execute(text(sql), {"pk": pk}).scalar_one() is None) == expires
        for sql in ("SELECT COUNT(*) FROM agents WHERE host_id=:pk",
                    "SELECT COUNT(*) FROM agents a JOIN agent_credentials c ON c.agent_id=a.id WHERE a.host_id=:pk",
                    "SELECT COUNT(*) FROM audit_events WHERE host_id=:pk AND action='agent.bind'"):
            assert conn.scalar(text(sql), {"pk": pk}) == int(not expires)


async def race(engine, lock_waits, first, revoke, report, rollback):
    owner_ready, second_started = Event(), Event()
    ids, errors, observed, injected = {}, [], [], []
    failure = OperationalError("test rollback", {}, Exception("injected after write"))

    def synchronize(conn, cursor, sql, params, context, many):
        if "FROM agents WHERE public_id" in sql:
            role = "revoke"
        elif "FROM agent_credentials c" in sql:
            role = "report"
        else:
            role = None
        if role:
            ids[role] = conn.connection.driver_connection.thread_id()
            if role != first:
                assert owner_ready.wait(4)
                second_started.set()
        owner_write = ("UPDATE agents SET revoked_at" in sql if first == "revoke" else
                       "INSERT INTO metric_snapshots" in sql or "UPDATE agents SET last_seen_at" in sql)
        if owner_write:
            owner_ready.set()
            assert second_started.wait(4)
            deadline = monotonic() + 1.5
            while monotonic() < deadline:
                if (ids["report" if first == "revoke" else "revoke"], ids[first]) in lock_waits():
                    observed.append(first)
                    return
            pytest.fail("No matching InnoDB wait observed")

    def fail_owner(conn, cursor, sql, params, context, many):
        if not rollback or injected or conn.connection.driver_connection.thread_id() != ids.get(first):
            return
        if any(marker in sql for marker in (
            "UPDATE hosts SET active_agent_id=NULL", "INSERT INTO archive_queue",
            "UPDATE agents SET last_seen_at",
        )):
            injected.append(first)
            raise failure

    def on_error(context):
        exc = context.original_exception
        if exc is not failure:
            errors.append(exc.args[0] if exc.args and isinstance(exc.args[0], int) else type(exc).__name__)

    event.listen(engine, "before_cursor_execute", synchronize)
    event.listen(engine, "after_cursor_execute", fail_owner)
    event.listen(engine, "handle_error", on_error)
    try:
        revoked, reported = await asyncio.gather(revoke, report)
    finally:
        event.remove(engine, "before_cursor_execute", synchronize)
        event.remove(engine, "after_cursor_execute", fail_owner)
        event.remove(engine, "handle_error", on_error)
    print("lock owner", observed, "revoke/report", revoked.status_code, reported.status_code, "errors", errors)
    assert observed == [first] and len(set(ids.values())) == 2
    assert injected == ([first] if rollback else [])
    assert not errors
    return revoked, reported


@pytest.mark.parametrize("endpoint", ["snapshots", "heartbeats"])
@pytest.mark.parametrize("first", ["revoke", "report"])
@pytest.mark.parametrize("trial", ["commit1", "commit2", "commit3", "rollback"])
def test_revoke_inflight(isolated_mysql, admin_session, lock_waits, endpoint, first, trial):
    engine = isolated_mysql
    admin_id, cookies, headers = admin_session
    with engine.begin() as db:
        agent, host, auth = binding(db)
        public = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"), {"id": agent})
    path = "agent/" + endpoint
    heartbeat = dict(seq=1, sent_at=stamp(utc()), run_id=new_id())
    point = sample()
    body = point if endpoint == "snapshots" else heartbeat
    rollback = trial == "rollback"
    url = f"agents/{public}/revoke"
    revoked, reported = asyncio.run(race(
        engine, lock_waits, first, post(url, headers=headers, cookies=cookies),
        post(path, body, auth), rollback))
    if rollback and first == "revoke":
        assert revoked.status_code == 503
        with engine.connect() as db:
            assert db.scalar(text("SELECT active_agent_id FROM hosts WHERE id=:id"), {"id": host}) == agent
        revoked = asyncio.run(post(url, headers=headers, cookies=cookies))
    assert revoked.status_code == 204
    success = 201 if endpoint == "snapshots" else 200
    if first == "report":
        expected = 503 if rollback else success
    else:
        expected = success if rollback else 401
    assert reported.status_code == expected
    denied = [reported] if expected == 401 else []
    # Include a duplicate readback attempt and a new write after revocation.
    for url, data in [("agent/snapshots", point), ("agent/snapshots", sample()),
                      ("agent/heartbeats", dict(heartbeat, seq=2, sent_at=stamp(utc())))]:
        denied.append(asyncio.run(post(url, data, auth)))
    for reply in denied:
        assert reply.status_code == 401 and reply.json()["error"]["code"] == "invalid_agent"
        assert not {"received_at", "duplicate", "server_time"} & reply.json().keys()
    with engine.connect() as db:
        state = db.execute(text("""SELECT a.revoked_at,c.revoked_at,h.active_agent_id,
            a.last_heartbeat_seq,a.run_id,a.last_seen_at FROM agents a
            JOIN agent_credentials c ON c.agent_id=a.id JOIN hosts h ON h.id=a.host_id
            WHERE a.id=:id"""), {"id": agent}).one()
        assert state[0] is not None and state[0] == state[1] and state[2] is None
        if expected == 200:
            assert state[3:5] == (1, heartbeat["run_id"])
            assert stamp(state[5]) == reported.json()["server_time"]
        else:
            assert state[3:] == (0, None, None)
        assert db.execute(text("""SELECT actor_id,request_id,result FROM audit_events
            WHERE host_id=:id AND action='agent.revoke'"""), {"id": host}).one() == (
            admin_id, revoked.headers["x-request-id"], "ok")
        for reply in denied:
            assert db.execute(text("SELECT result FROM audit_events WHERE request_id=:rid"),
                              {"rid": reply.headers["x-request-id"]}).one() == ("invalid_agent",)
        assert db.scalar(text("SELECT COUNT(*) FROM metric_snapshots WHERE agent_id=:id"),
                         {"id": agent}) == int(expected == 201)
        if expected == 201:
            verify_effects(db, agent, host, point, reported, [])
        else:
            assert not db.scalar(text("""SELECT COUNT(*) FROM audit_events
                WHERE host_id=:id AND action='snapshot.insert'"""), {"id": host})
    assert engine.pool.checkedout() == 0
