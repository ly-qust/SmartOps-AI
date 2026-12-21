"""真实临时库。故意使用相同名称与范围，确认类型由服务器路由和任务共同决定。"""
import asyncio
import json
from threading import Barrier

import httpx
from sqlalchemy import text

from app import runtime_reads as runtime, containers
from app.main import app
from app.security import issue, new_id, stamp, utc
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def test_runtime_reads(isolated_mysql,admin_session,tmp_path,monkeypatch):
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"sources.json")
    monkeypatch.setattr(containers,"CONFIG",tmp_path/"containers.json")
    asyncio.run(exercise(isolated_mysql,admin_session))


def test_session_limit_across_hosts(isolated_mysql,admin_session,tmp_path,monkeypatch):
    """两个连接先完成会话认证，再同时争夺同一会话最后一个名额。"""
    uid,cookies,headers = admin_session
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"limit.json")
    sources = []
    with isolated_mysql.begin() as db:
        for _ in range(5):
            aid,hid,_ = binding(db)
            host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
            agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
            sources.append(dict(host_id=host,agent_id=agent,ids=["worker"],readers=[uid]))
    runtime.CONFIG.write_text(json.dumps(dict(processes=sources)))
    barrier = Barrier(2,timeout=8)
    original = runtime.lock_binding
    def synchronized(db,host):
        original(db,host)
        barrier.wait()
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                base_url="https://localhost/api/v1/",cookies=cookies,headers=headers) as web:
            async def create(source):
                return (await web.post("hosts/"+source["host_id"]+"/processes",json={})).status_code
            for source in sources[:3]:
                assert await create(source)==202
            monkeypatch.setattr(runtime,"lock_binding",synchronized)
            assert sorted(await asyncio.gather(*map(create,sources[3:])))==[202,429]
    asyncio.run(run())


async def exercise(engine,admin):
    _,cookies,headers = admin
    with engine.begin() as db:
        aid,hid,credentials = binding(db)
        _,_,other = binding(db)
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    opts=dict(transport=httpx.ASGITransport(app=app,client=("127.0.0.43",1234)),base_url="https://localhost/api/v1/")
    origin={"Origin":"https://127.0.0.1:15173"}
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers=origin) as web,
                httpx.AsyncClient(**opts,headers=origin) as second,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        account=dict(login=new_id(),password=issue())
        uid=(await api.post("users",json=dict(account,role="viewer"))).raise_for_status().json()["id"]
        await sign_in(web,account)
        await sign_in(second,account)
        base=f"hosts/{host}/"
        grant=f"users/{uid}/grants/{host}"
        assert (await api.put(grant,json={"enabled":True})).status_code==204
        assert (await web.post(base+"services",json={})).status_code==403
        cfg=dict(host_id=host,agent_id=agent,readers=[uid],ids=["lab.service"])
        runtime.CONFIG.write_text(json.dumps(dict(processes=[cfg],services=[cfg])))
        containers.CONFIG.write_text(json.dumps(dict(sources=[dict(cfg,ids=["b"*64])])))
        assert (await api.post(base+"services",json={})).status_code==403
        for path,data in [("processes",{"pid":1,"action":"kill"}),("services",{"action":"restart"}),
                          ("services",{"ids":["unknown.service"]}),("processes?pid=2",{})]:
            assert (await web.post(base+path,json=data)).status_code==403
        with engine.connect() as db:
            assert db.scalar(text("""SELECT COUNT(*) FROM audit_events WHERE actor_id=:uid
                AND actor_type='user' AND result='read_only_scope'"""),dict(uid=uid))==4
            assert db.scalar(text("SELECT COUNT(*) FROM runtime_reads WHERE user_id=:uid"),dict(uid=uid))==0

        async def create(topic):
            return (await web.post(base+topic,json={})).raise_for_status().json()["read_id"]
        p,s,c,duplicate=await asyncio.gather(*(create(t) for t in ("processes","services","containers","processes")))
        assert len({p,s,c})==3 and p==duplicate
        claim="agent/read-requests/claim"
        assert (await reader.post(claim,json={})).status_code==204
        assert (await reader.post(claim,json={"type":"services.status"},headers=other)).status_code==204
        async def take(kind):
            r=await reader.post(claim,json={"type":kind})
            return r.raise_for_status().json() if r.status_code!=204 else None
        sj,pj,cj=await asyncio.gather(take("services.status"),take("processes.list"),take("containers.list"))
        assert [j["read_id"] for j in (sj,pj,cj)]==[s,p,c]
        assert await take("processes.list") is None
        assert (await web.get(base+"services/"+p)).status_code==404
        assert (await second.get(base+"processes/"+p)).status_code==404
        now=stamp(utc())
        def body(job):
            return dict(lease_id=job["lease_id"],observed_at=now,status="ok",items=[])
        def endpoint(rid,name):
            return f"agent/read-requests/{rid}/{name}-result"
        process=endpoint(p,"process")
        service=endpoint(s,"service")
        assert (await reader.post(endpoint(s,"process"),json=body(sj))).status_code==404
        assert (await reader.post(process,json=body(pj),headers=other)).status_code==404
        missing=dict(name="unknown.service",availability="missing")
        assert (await reader.post(service,json=dict(body(sj),items=[missing]))).status_code==403
        row=dict(name="hidden",pid=1,started=now,state="S",cpu=None,quality="warmup",rss=0,memory_pct=0)
        assert (await reader.post(process,json=dict(body(pj),items=[row]))).status_code==403
        row["name"]="lab.service"
        payload=dict(body(pj),items=[row])
        assert (await reader.post(process,json=dict(payload,cmdline="test"))).status_code==422
        assert (await reader.post(process,json=dict(payload,raw="x"*66000))).status_code==413
        assert (await reader.post(process,json=dict(payload,lease_id=new_id()))).status_code==409
        for _ in range(2):
            assert (await reader.post(process,json=payload)).status_code==204
        assert (await reader.post(process,json=body(pj))).status_code==409
        assert (await web.get(base+"processes/"+p)).json()["items"][0]["cpu"] is None
        assert (await reader.post(service,json=dict(body(sj),status="unsupported"))).status_code==204
        assert (await web.get(base+"services/"+s)).json()["status"]=="unsupported"
        assert (await reader.post(endpoint(c,"container"),json=dict(body(cj),sampled_at=now))).status_code==204
        assert (await web.get(base+"containers/"+c)).json()["status"]=="ok"
        next_id=await create("services")
        job=await take("services.status")
        runtime.CONFIG.write_text(json.dumps(dict(processes=[cfg],services=[])))
        assert (await reader.post(endpoint(next_id,"service"),json=dict(body(job),status="restricted"))).status_code==403
        assert (await web.get(base+"services/"+s)).status_code==403
        assert (await api.put(grant,json={"enabled":False})).status_code==204
        assert (await web.get(base+"processes/"+p)).status_code==403
