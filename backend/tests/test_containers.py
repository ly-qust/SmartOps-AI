"""容器来源权限、会话、并发领取和过期。仅使用隔离 MySQL。"""
import asyncio
from datetime import timedelta
import json

import httpx
from sqlalchemy import text

from app import containers, runtime_reads
from app.main import app
from app.security import new_id, stamp, utc, issue
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def test_container_protocol(isolated_mysql, admin_session, monkeypatch, tmp_path):
    monkeypatch.setattr(containers,"CONFIG",tmp_path/"container-sources.json")
    asyncio.run(exercise(isolated_mysql,admin_session,monkeypatch))


async def exercise(engine, admin, patch):
    _, cookies, headers = admin
    now = utc()
    patch.setattr(runtime_reads,"utc",lambda:now)
    with engine.begin() as db:
        aid,hid,credentials = binding(db)
        _,_,other = binding(db)
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    opts = dict(transport=httpx.ASGITransport(app=app,client=("127.0.0.32",1234)),base_url="https://localhost/api/v1/")
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers={"Origin":"https://127.0.0.1:15173"}) as web,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        account = dict(login=new_id(),password=issue())
        uid = (await api.post("users",json=dict(account,role="viewer"))).raise_for_status().json()["id"]
        await sign_in(web,account)
        path = f"hosts/{host}/containers"
        assert (await web.post(path,json={})).status_code == 403
        cfg = dict(host_id=host, agent_id=agent, ids=["a"*64], readers=[uid])
        containers.CONFIG.write_text(json.dumps(dict(sources=[cfg])))
        assert (await api.post(path,json={})).status_code == 403
        assert (await web.post(path,json={})).status_code == 403
        grant = f"users/{uid}/grants/{host}"
        assert (await api.put(grant,json={"enabled":True})).status_code == 204
        assert (await web.post(path,json={"action":"stop"})).status_code == 422
        assert (await web.post(path,json={},headers={"X-CSRF-Token":""})).status_code == 403
        async def create():
            return (await web.post(path,json={})).raise_for_status().json()["read_id"]
        rid, duplicate = await asyncio.gather(create(),create())
        assert duplicate == rid
        get = path+"/"+rid
        existing, polled = await asyncio.gather(create(),web.get(get))
        assert existing == rid and polled.json()["state"] == "queued"
        assert (await web.get(f"hosts/{new_id()}/containers/{rid}")).status_code == 404
        claim = "agent/read-requests/claim"
        query = {"type":"containers.list"}
        assert (await reader.post(claim,json={})).status_code == 204
        assert (await reader.post(claim,json=query,headers=other)).status_code == 204
        replies = await asyncio.gather(reader.post(claim,json=query),reader.post(claim,json=query))
        assert sorted(r.status_code for r in replies) == [200,204]
        job = next(r.json() for r in replies if r.status_code == 200)
        assert job["read_id"] == rid and job["params"] == {"ids":cfg["ids"]}
        endpoint = f"agent/read-requests/{rid}/container-result"
        get = path+"/"+rid
        data = dict(lease_id=job["lease_id"],items=[],observed_at=stamp(now),sampled_at=stamp(now),status="ok")
        assert (await reader.post(endpoint,json=data,headers=other)).status_code == 404
        assert (await reader.post(endpoint,json=dict(data,raw="x"*66000))).status_code == 413
        assert (await reader.post(endpoint,json=dict(data,env=[]))).status_code == 422
        row = dict(id="b"*64,name="local",image="mysql:8.4",digest="sha256:"+"a"*64,
                   state="exited",started=None,finished=stamp(now),exit_code=1,ports=[],
                   networks=[],mounts=[],memory_limit=None,cpu_limit=None,sample=None)
        assert (await reader.post(endpoint,json=dict(data,items=[row]))).status_code == 403
        assert (await reader.post(endpoint,json=dict(data,sampled_at=stamp(now-timedelta(hours=1))))).status_code == 422
        assert (await reader.post(endpoint,json=dict(data,items=[dict(row,env=[])]))).status_code == 422
        now += timedelta(seconds=16)
        second = (await reader.post(claim,json=query)).raise_for_status().json()
        assert second["lease_id"] != job["lease_id"]
        assert (await reader.post(endpoint,json=data)).status_code == 409
        data["lease_id"] = second["lease_id"]
        for _ in range(2):
            assert (await reader.post(endpoint,json=data)).status_code == 204
        assert (await reader.post(endpoint,json=dict(data,status="restricted"))).status_code == 409
        assert (await api.get(get)).status_code == 404
        assert (await web.get(get)).json()["items"] == []
        assert (await api.put(grant,json={"enabled":False})).status_code == 204
        assert (await web.get(get)).status_code == 403
        assert (await api.put(grant,json={"enabled":True})).status_code == 204
        with runtime_reads._lock:
            key = next(k for k in runtime_reads._cache if k[0] == rid)
            runtime_reads._cache[key] = (0,{})
        runtime_reads.purge()
        assert (await web.get(get)).json() == {"state":"expired"}
        rid = await create()
        job = (await reader.post(claim,json=query)).json()
        cfg["ids"] = ["b"*64]
        containers.CONFIG.write_text(json.dumps(dict(sources=[cfg])))
        data["lease_id"] = job["lease_id"]
        assert (await reader.post(f"agent/read-requests/{rid}/container-result",json=data)).status_code == 403
        rid = await create()
        now += timedelta(seconds=41)
        assert (await web.get(path+"/"+rid)).json()["state"] == "expired"
        rid = await create()
        for _ in range(2):
            assert (await reader.post(claim,json=query)).json()["read_id"] == rid
            now += timedelta(seconds=16)
        assert (await reader.post(claim,json=query)).status_code == 204
        assert (await web.get(path+"/"+rid)).json()["state"] == "failed"
        rid = await create()
        assert (await api.post("agents/"+agent+"/revoke")).status_code == 204
        assert (await reader.post(claim,json=query)).status_code == 401
        assert (await web.get(path+"/"+rid)).status_code == 403
