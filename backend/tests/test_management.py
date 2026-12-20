"""管理员会话与真实独立事务覆盖用户、设备和归档全流程。"""
import asyncio
import httpx
import pytest
from sqlalchemy import text
from app.main import app
from app.security import new_id, issue, stamp, utc
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import sample


def test_management(isolated_mysql, admin_session):
    if isolated_mysql is None:
        pytest.skip("requires disposable instance")
    asyncio.run(exercise(admin_session, isolated_mysql))


async def exercise(session, engine):
    actor, cookies, headers = session
    url = "https://localhost/api/v1/"
    transport = httpx.ASGITransport(app=app, client=("127.0.0.6", 5012))
    async with (httpx.AsyncClient(base_url=url,transport=transport,cookies=cookies,headers=headers) as admin,
                httpx.AsyncClient(base_url=url,transport=transport,headers={"Origin":"https://127.0.0.1:15173"}) as reader):
        user = {"login":new_id(),"password":issue()}
        created = await admin.post("users",json=dict(user,role="viewer"))
        assert created.status_code == 201
        uid = created.json()["id"]
        change = dict(role="operator",enabled=True)
        assert (await admin.patch(f"users/{actor}",json=change)).status_code == 409
        await sign_in(reader,user)
        assert (await reader.get("users")).status_code == 403
        assert (await reader.get("audit")).status_code == 403
        assert (await admin.patch(f"users/{uid}",json=change)).status_code == 204
        assert (await reader.get("session")).status_code == 401
        await sign_in(reader,user)
        pid = (await admin.post("hosts",json=dict(name=new_id(),scope="vm"))).json()["id"]
        path = "hosts/"+pid
        grant = f"users/{uid}/grants/{pid}"
        assert (await reader.put(grant,json=dict(enabled=True))).status_code == 403
        assert (await admin.put(grant,json=dict(enabled=True))).status_code == 204
        edit = dict(name=new_id(),interval_s=15,group_name="测试组",tags=["db","db"],notes="测试")
        assert (await admin.patch(path,json=edit)).status_code == 204
        assert (await reader.get(path)).json()["tags"] == ["db"]
        code = (await admin.post(path+"/enrollments")).json()["enrollment"]
        reg = (await admin.post("agents/register",json=dict(hostname="fixture",os="Linux",version="1"),
                                headers={"Authorization":"Enrollment "+code})).json()
        old = {"Authorization":"Bearer "+reg["token"]}
        rotate = "agents/"+reg["agent_id"]+"/rotation"
        assert (await reader.post(rotate)).status_code == 403
        ticket = (await admin.post(rotate)).json()["ticket"]
        assert (await admin.post("agent/rotate",headers=old,json=dict(ticket=issue()))).status_code == 401
        replies = await asyncio.gather(*(admin.post("agent/rotate",headers=old,json=dict(ticket=ticket))
                                         for _ in range(2)))
        assert sorted(r.status_code for r in replies) == [200,401]
        new = next(r.json() for r in replies if r.status_code==200)
        auth = {"Authorization":"Bearer "+new["token"]}
        assert (await admin.post("agent/rotate",headers=auth,json=dict(ticket=ticket))).status_code == 401
        point = sample()
        point["details"] = dict(cores=[None,0], blocks={}, mounts={}, ipv4={"eth0":"192.0.2.1"},
            connections=None, processes=2, cached_bytes=0, user_s=2, system_s=1, user_pct=None,
            system_pct=None, quality={"connections":"denied"})
        invalid = dict(point,details=dict(point["details"],ipv4={"eth0":"999.2.1.256"}))
        assert (await admin.post("agent/snapshots",headers=auth,json=invalid)).status_code == 422
        assert (await admin.post("agent/snapshots",headers=old,json=point)).status_code == 401
        assert (await admin.post("agent/snapshots",headers=auth,json=point)).status_code == 201
        assert (await admin.post("agent/snapshots",headers=auth,json=point)).status_code == 200
        assert (await reader.get(path+"/metrics/latest")).json()["details"] == point["details"]
        beat = dict(seq=1,run_id=new_id(),sent_at=stamp(utc()))
        assert (await admin.post("agent/heartbeats",headers=auth,json=beat)).status_code == 200
        with engine.begin() as db:
            db.execute(text("UPDATE agents SET last_seen_at=UTC_TIMESTAMP()-INTERVAL 60 SECOND "
                            "WHERE public_id=:id"),dict(id=reg["agent_id"]))
        events = (await reader.get("resources")).json()["events"]
        assert {"agent.online","agent.timeout"} <= {e["action"] for e in events}
        assert (await admin.post("agent/heartbeats",headers=auth,json=dict(beat,seq=2))).status_code == 200
        resources = (await reader.get("resources")).raise_for_status().json()
        actions = {e["action"] for e in resources["events"]}
        assert "agent.recovered" in actions and "agent.timeout" not in actions
        assert len(resources["items"]) == 15
        assert [r["id"] for r in resources["ranks"]] == [pid]
        assert {e["public_id"] for e in resources["events"]} == {pid}
        assert (await reader.get(path+"/metrics/latest")).json()["current_binding"]
        assert (await reader.post(path+"/archive")).status_code == 403
        assert (await admin.post(path+"/archive")).status_code == 204
        assert (await admin.post("agent/snapshots",headers=auth,json=point)).status_code == 401
        assert (await admin.post("agent/heartbeats",headers=auth,json=dict(seq=1,run_id=new_id(),sent_at=stamp(utc())))).status_code == 401
        assert (await admin.post(path+"/enrollments")).status_code == 404
        assert not (await reader.get("resources")).json()["ranks"]
        assert not (await reader.get(path+"/metrics/latest")).json()["current_binding"]
        assert (await reader.get("overview")).json()["total"] == 0
        assert (await reader.get("hosts?archived=true")).json()["items"][0]["id"] == pid
        assert (await reader.get(path+"/metrics/latest")).json()["batch_id"] == point["batch_id"]
        assert (await admin.put(grant,json=dict(enabled=False))).status_code == 204
        assert (await reader.get(path+"/metrics")).status_code == 404
        assert (await reader.get("resources")).json()["events"] == []
        history = await admin.get("audit")
        assert ticket not in history.text and user["password"] not in history.text
        assert {"grant.allow","grant.withdraw","host.archive","agent.rotate"} <= {
            r["action"] for r in history.json()["items"]}


def test_mutual_demotion(isolated_mysql, admin_session):
    if isolated_mysql is None:
        pytest.skip("requires disposable instance")
    asyncio.run(demote(admin_session))


async def demote(session):
    actor,cookies,headers = session
    url = "https://localhost/api/v1/"
    transport = httpx.ASGITransport(app=app,client=("127.0.0.7",5013))
    async with (httpx.AsyncClient(base_url=url,transport=transport,cookies=cookies,headers=headers) as a,
                httpx.AsyncClient(base_url=url,transport=transport,headers={"Origin":"https://127.0.0.1:15173"}) as b):
        first = dict(login=new_id(),password=issue())
        actor = (await a.post("users",json=dict(first,role="admin"))).json()["id"]
        account = dict(login=new_id(),password=issue())
        other = (await a.post("users",json=dict(account,role="admin"))).json()["id"]
        await sign_in(a,first)
        await sign_in(b,account)
        change = dict(role="viewer",enabled=True)
        responses = await asyncio.gather(a.patch(f"users/{other}",json=change),
                                         b.patch(f"users/{actor}",json=change))
        assert sorted(r.status_code for r in responses) in ([204,401],[204,403])
        assert sorted([(await a.get("users")).status_code,(await b.get("users")).status_code]) == [200,401]
