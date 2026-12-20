"""Opt-in transactional MySQL tests. No test rows committed or exported."""
from datetime import timedelta
import os

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import connect_engine, verify_instance
from app.main import app
from app.security import PASSWORDS, db_session, issue, new_id, snapshot_session, stamp, utc

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def lab(isolated_mysql):
    if not isolated_mysql and os.getenv("SMARTOPS_MYSQL_TEST") != "1":
        pytest.skip("requires opt-in MySQL")
    engine = connect_engine(migration=True)
    with engine.connect() as conn:
        outer = conn.begin()
        verify_instance(conn)
        password = issue()
        accounts = {}
        for role in ("admin", "viewer"):
            accounts[role] = {"login": new_id(), "password": password}
            conn.execute(text("INSERT INTO users (login,password_hash,role) VALUES (:name,:p,:r)"),
                         dict(name=accounts[role]["login"], p=PASSWORDS.hash(password), r=role))

        def scoped():
            with Session(bind=conn, join_transaction_mode="create_savepoint") as db:
                yield db

        app.dependency_overrides[db_session] = scoped
        app.dependency_overrides[snapshot_session] = scoped
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                          base_url="https://localhost/api/v1/",
                                          headers={"Origin": "https://127.0.0.1:15173"}) as client:
                yield client, accounts, conn
        finally:
            app.dependency_overrides.clear()
            outer.rollback()
    engine.dispose()


async def sign_in(http, account):
    response = await http.post("session", json=account)
    assert response.status_code == 200
    assert all(flag in response.headers["set-cookie"].lower() for flag in ("httponly","secure","samesite=strict"))
    http.headers["X-CSRF-Token"] = response.json()["csrf"]


async def bind(lab):
    http, credentials, _ = lab
    await sign_in(http, credentials["admin"])
    create = await http.post("hosts", json={"name":new_id(),"scope":"vm"})
    assert create.status_code == 201
    host = "hosts/" + create.json()["id"]
    ticket = (await http.post(host+"/enrollments")).json()["enrollment"]
    registration = {"hostname":"test","os":"Linux","version":"0.1.0"}
    headers = {"Authorization":"Enrollment "+ticket}
    result = await http.post("agents/register", headers=headers, json=registration)
    assert result.status_code == 201
    assert (await http.post("agents/register", headers=headers, json=registration)).status_code == 401
    agent = result.json()
    return host, agent, {"Authorization":"Bearer "+agent["token"]}


def fixture_sample():
    # Synthetic only. Concurrent commit tests use a disposable database.
    return dict(schema_version=1, batch_id=new_id(), sampled_at=stamp(utc()), interval_s=15,
        metrics=dict(cpu_pct=None,cpu_count=2,load_1=0,load_5=0,load_15=0,mem_total_bytes=1024,
                     mem_available_bytes=512,mem_pct=50,swap_total_bytes=100,swap_used_bytes=0,
                     swap_pct=0,uptime_s=3),quality={"cpu_pct":"warmup"},
        devices=[dict(kind="filesystem",device_key="/",quality={},
                      metrics=dict(fs_total_bytes=100,fs_used_bytes=30,fs_free_bytes=70,
                                   fs_pct=30,filesystem_id="a"*32))])


async def test_login_csrf_authz_logout(lab):
    http, accounts, _ = lab
    host, _, _ = await bind(lab)
    assert (await http.delete("session",headers={"X-CSRF-Token":"bad"})).status_code == 403
    assert (await http.delete("session")).status_code == 204
    assert (await http.get("hosts")).status_code == 401
    await sign_in(http, accounts["viewer"])
    assert (await http.get("overview")).json()["total"] == 0
    assert (await http.get("hosts")).json()["items"] == []
    for suffix in ("","/metrics","/metrics/latest"):
        assert (await http.get(host+suffix)).status_code == 404
    assert (await http.post("hosts",json={"name":"test","scope":"vm"})).status_code == 403


async def test_granted_viewer_sees_only_own_host(lab):
    http, accounts, conn = lab
    path, _, headers = await bind(lab)
    uid = path.split("/")[1]
    other = (await http.post("hosts", json={"name": new_id(), "scope": "wsl2"})).json()["id"]
    conn.execute(text("""INSERT INTO host_grants(user_id,host_id)
        SELECT u.id,h.id FROM users u CROSS JOIN hosts h
        WHERE u.login=:login AND h.public_id=:uid"""),
        dict(login=accounts["viewer"]["login"], uid=uid))
    point = fixture_sample()
    assert (await http.post("agent/snapshots", json=point, headers=headers)).status_code == 201
    assert (await http.delete("session")).status_code == 204
    assert (await http.get(path, headers=headers)).status_code == 401
    await sign_in(http, accounts["viewer"])
    assert (await http.get("overview")).json()["total"] == 1
    assert [item["id"] for item in (await http.get("hosts")).json()["items"]] == [uid]
    assert (await http.get(path+"/metrics/latest")).json()["batch_id"] == point["batch_id"]
    assert (await http.get(f"hosts/{other}/metrics")).status_code == 404
    assert (await http.post(path+"/enrollments")).status_code == 403
    assert (await http.post("agent/snapshots", json=point)).status_code == 401


async def test_expired_session_and_reissued_enrollment(lab):
    http, accounts, conn = lab
    await sign_in(http, accounts["admin"])
    uid = (await http.post("hosts",json={"name":new_id(),"scope":"vm"})).json()["id"]
    path = f"hosts/{uid}/enrollments"
    old = (await http.post(path)).json()["enrollment"]
    current = (await http.post(path)).json()["enrollment"]
    assert old != current
    response = await http.post("agents/register", headers={"Authorization":"Enrollment "+old},
                               json={"hostname":"test","os":"Linux","version":"0.1.0"})
    assert response.status_code == 401 and old not in response.text
    conn.execute(text("""UPDATE sessions s JOIN users u ON u.id=s.user_id
        SET s.touched_at=:ts WHERE u.login=:login"""),
        dict(ts=utc()-timedelta(minutes=31), login=accounts["admin"]["login"]))
    assert (await http.get("hosts")).status_code == 401


async def test_credential_and_validation(lab,caplog):
    http, _, _ = lab
    host, agent, auth = await bind(lab)
    data = fixture_sample()
    assert (await http.post("agent/snapshots",json=data,headers={"Authorization":"Bearer "+issue()})).status_code==401
    for invalid in (dict(data,host_id=new_id()),dict(data,metrics=dict(data["metrics"],mem_pct=101)),
                    dict(data,devices=data["devices"]*2)):
        response = await http.post("agent/snapshots",json=invalid,headers=auth)
        assert response.status_code==422
        assert "input" not in response.text
    assert (await http.post("agent/snapshots",content=b"x"*(1024**2+1),headers=auth)).status_code==413
    assert (await http.post("agents/"+agent["agent_id"]+"/revoke")).status_code==204
    assert (await http.post("agent/snapshots",json=data,headers=auth)).status_code==401
    for url in ("hosts",host,"overview",host+"/metrics/latest"):
        assert agent["token"] not in (await http.get(url)).text
    assert agent["token"] not in caplog.text


async def test_duplicate_replay_history(lab):
    http, _, conn = lab
    host, agent, auth = await bind(lab)
    data = fixture_sample()
    data["devices"].append(dict(kind="network",device_key="eth0",quality={},
                                 metrics=dict(rx_bytes=1,tx_bytes=2,rx_bytes_s=0,tx_bytes_s=0)))
    first = await http.post("agent/snapshots",json=data,headers=auth)
    data["devices"].reverse()
    replay = await http.post("agent/snapshots",json=data,headers=auth)
    assert first.status_code==201 and replay.status_code==200 and replay.json()["duplicate"]
    assert first.json()["received_at"]==replay.json()["received_at"]
    assert conn.scalar(text("SELECT count(*) FROM metric_snapshots WHERE batch_id=:b"),
                       {"b":data["batch_id"]}) == 1
    data["metrics"]["load_1"]=2
    assert (await http.post("agent/snapshots",json=data,headers=auth)).status_code==409
    data.update(sampled_at=stamp(utc()-timedelta(minutes=2)),batch_id=new_id())
    assert (await http.post("agent/snapshots",json=data,headers=auth)).status_code==201
    assert (await http.get(host+"/metrics/latest")).json()["batch_id"]==first.json()["batch_id"]
    assert len((await http.get(host+"/metrics")).json()["items"])==2
    assert (await http.get(host+"/metrics",params={"start":stamp(utc()-timedelta(hours=2))})).status_code==422
    assert (await http.get(host)).json()["status"]=="unknown"


async def test_adjacent_site_windows(lab):
    http,_,_=lab
    host,_,auth=await bind(lab)
    boundary=utc()-timedelta(seconds=30)
    ids=[]
    for i,seconds in enumerate((-15,0,0)):
        point=fixture_sample()
        point["sampled_at"]=stamp(boundary+timedelta(seconds=seconds))
        if i==2:
            point["devices"][0]["metrics"].update(filesystem_id="b"*32,fs_total_bytes=150)
        ids.append(point["batch_id"])
        assert (await http.post("agent/snapshots",json=point,headers=auth)).status_code==201
    windows=[]
    for offset in (-30,0):
        params=dict(start=stamp(boundary+timedelta(seconds=offset)),end=stamp(boundary+timedelta(seconds=offset+30)))
        windows.append((await http.get(host+"/metrics",params=params)).json()["items"])
    assert [len(w) for w in windows]==[1,2]
    assert [r["batch_id"] for w in windows for r in w]==ids
    assert windows[1][-1]["changes"]==["filesystem","capacity"]


async def test_heartbeat_and_staleness(lab):
    http, _, conn = lab
    host, agent, auth = await bind(lab)
    body = dict(seq=1,run_id=new_id(),sent_at=stamp(utc()))
    assert (await http.post("agent/heartbeats",json=body,headers=auth)).status_code==200
    assert (await http.post("agent/heartbeats",json=body,headers=auth)).status_code==409
    assert (await http.post("agent/heartbeats",headers=auth,json=dict(body,seq=2,sent_at=stamp(utc()-timedelta(seconds=40))))).status_code==422
    conn.execute(text("UPDATE agents SET last_seen_at=:t WHERE public_id=:agent"),
                 dict(t=utc()-timedelta(seconds=47),agent=agent["agent_id"]))
    old = dict(fixture_sample(),sampled_at=stamp(utc()-timedelta(minutes=1)))
    assert (await http.post("agent/snapshots",json=old,headers=auth)).status_code==201
    assert (await http.get(host)).json()["status"]=="offline"
    assert (await http.get(host+"/metrics/latest")).json()["freshness"]=="stale"
    assert (await http.post("agent/heartbeats",json=dict(body,seq=3,run_id=new_id()),headers=auth)).status_code==200
    assert (await http.get(host)).json()["status"]=="online"


async def test_insert_failure_rolls_back(lab):
    http, _, conn = lab
    _, _, auth = await bind(lab)
    point = fixture_sample()
    def interrupt(conn,cursor,statement,parameters,context,executemany):
        if statement.startswith("INSERT INTO metric_devices"):
            raise OperationalError("injected",{},Exception("test dependency outage"))
    event.listen(conn,"before_cursor_execute",interrupt)
    try:
        result = await http.post("agent/snapshots",json=point,headers=auth)
        assert result.status_code==503 and "received_at" not in result.text
    finally:
        event.remove(conn,"before_cursor_execute",interrupt)
    assert conn.scalar(text("SELECT COUNT(*) FROM metric_snapshots WHERE batch_id=:b"),
                       dict(b=point["batch_id"]))==0
