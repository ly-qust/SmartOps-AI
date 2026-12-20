"""验证角色与资源授权的交集，授权变化由隔离库独立事务提交。"""
import asyncio

import httpx
import pytest
from sqlalchemy import text

from app import database
from app.admin import provision
from app.main import app
from app.security import issue, new_id
from tests.test_monitor import sign_in
from tests.test_snapshot_concurrency import binding, sample, send


def test_unknown_role_rejected_before_connecting():
    with pytest.raises(ValueError, match="Unknown role"):
        provision(new_id(), issue(), "invalid")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["admin", "operator", "viewer"])
async def test_host_access(isolated_mysql, role):
    if isolated_mysql is None:
        pytest.skip("requires --isolated-mysql")
    account = {"login": new_id(), "password": issue()}
    provision(**account, role=role)
    engine = database.connect_engine(migration=True)
    try:
        with engine.begin() as db:
            database.verify_instance(db)
            uid = db.scalar(text("SELECT id FROM users WHERE login=:login"), {"login": account["login"]})
            # 先插入未授权的 B，检查分页是否在授权过滤之后执行。
            _, other, other_auth = binding(db)
            agent, host, auth = binding(db)
            a, b = [db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"), {"id": pk})
                    for pk in (host, other)]
            public = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"), {"id":agent})
        point = sample()
        assert (await send(auth, point)).status_code == 201
        assert (await send(other_auth, sample())).status_code == 201
        transport = httpx.ASGITransport(app=app, client=("127.0.0.2", 50001))
        async with httpx.AsyncClient(transport=transport, base_url="https://localhost/api/v1/",
                                     headers={"Origin":"https://127.0.0.1:15173"}) as client:
            path = f"hosts/{a}"
            assert (await client.get(path)).status_code == 401
            await sign_in(client, account)
            assert (await client.get("session")).json()["role"] == role
            if role == "admin":
                assert (await client.get(path)).status_code == 200
                assert (await client.get(f"hosts/{b}")).status_code == 200
                assert (await client.get("overview")).json()["total"] >= 2
                assert (await client.post(f"agents/{public}/revoke")).status_code == 204
                assert (await client.post(path+"/enrollments")).status_code == 201
                # 保留原 cookie，模拟独立事务降权及禁用，不能复用登录时的管理员身份。
                with engine.begin() as db:
                    db.execute(text("UPDATE users SET role='operator' WHERE id=:uid"), {"uid":uid})
                assert (await client.get("session")).json()["role"] == "operator"
                assert (await client.get(path)).status_code == 404
                assert (await client.post(path+"/enrollments")).status_code == 403
                with engine.begin() as db:
                    db.execute(text("UPDATE users SET disabled_at=UTC_TIMESTAMP() WHERE id=:uid"), {"uid":uid})
                assert (await client.get("session")).status_code == 401
                return

            assert (await client.get("overview")).json()["total"] == 0
            assert (await client.get(path)).status_code == 404
            with engine.begin() as db:
                db.execute(text("INSERT INTO host_grants(user_id,host_id) VALUES (:u,:h)"),
                           {"u":uid, "h":host})
            assert (await client.get("overview")).json() == dict(total=1, unknown=1, online=0, offline=0)
            page = (await client.get("hosts?limit=1")).json()
            assert [item["id"] for item in page["items"]] == [a] and page["next_cursor"] is None
            assert (await client.get(path)).json()["id"] == a
            assert (await client.get(path+"/metrics/latest")).json()["batch_id"] == point["batch_id"]
            assert (await client.get(path+"/metrics")).json()["items"][0]["batch_id"] == point["batch_id"]

            async def denied(url, code, body=None):
                res = await client.get(url) if body is None else await client.post(url, json=body)
                assert res.status_code == code
                assert "enrollment" not in res.json() and "metrics" not in res.json()
                with isolated_mysql.connect() as db:
                    record = db.execute(text("SELECT actor_type,actor_id,result,action FROM audit_events "
                                             "WHERE request_id=:rid"), {"rid":res.json()["request_id"]}).one()
                    route = url.replace(a, "{host_id}").replace(b, "{host_id}").replace(public, "{agent_id}")
                    assert tuple(record) == ("user", uid, "forbidden" if code == 403 else "not_found",
                                             "/api/v1/"+route)

            suffixes = ("", "/metrics/latest", "/metrics")
            for suffix in suffixes:
                await denied(f"hosts/{b}"+suffix, 404)
            await denied("hosts", 403, {"name":new_id(), "scope":"vm"})
            await denied(path+"/enrollments", 403, {})
            await denied(f"agents/{public}/revoke", 403, {})
            assert (await client.get(path)).json()["agent_id"] == public

            # 撤权提交后并发重查；保留原会话以排除重新登录带来的影响。
            with engine.begin() as db:
                assert db.execute(text("DELETE FROM host_grants WHERE user_id=:u AND host_id=:h"),
                                  {"u":uid, "h":host}).rowcount == 1
            await asyncio.gather(*(denied(path+suffix, 404) for suffix in suffixes))
            assert (await client.get("hosts")).json()["items"] == []
            assert (await client.get("overview")).json()["total"] == 0
            assert (await client.get("session")).status_code == 200
    finally:
        engine.dispose()
