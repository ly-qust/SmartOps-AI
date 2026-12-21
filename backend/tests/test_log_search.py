"""实际路由与一次性 MySQL。检索数据限内存，禁止按任意资源读取。"""
import asyncio
from datetime import timedelta
import json

import httpx
from sqlalchemy import text

from app import log_search as logs, runtime_reads
from app.main import app
from app.security import issue, new_id, stamp, utc
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def test_search(isolated_mysql,admin_session,monkeypatch,tmp_path):
    monkeypatch.setattr(logs,"CONFIG",tmp_path/"sources.json")
    asyncio.run(scenario(isolated_mysql,admin_session))


async def scenario(engine,admin):
    _,cookies,headers=admin
    with engine.begin() as db:
        aid,hid,credentials=binding(db)
        _,_,other=binding(db)
        host=db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent=db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    path=f"hosts/{host}/logs"
    opts=dict(transport=httpx.ASGITransport(app=app,client=("127.0.0.63",2345)),base_url="https://localhost/api/v1/")
    origin={"Origin":"https://127.0.0.1:15173"}
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers=origin) as web,httpx.AsyncClient(**opts,headers=origin) as second,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        account=dict(login=new_id(),password=issue())
        uid=(await api.post("users",json=dict(account,role="viewer"))).raise_for_status().json()["id"]
        await sign_in(web,account)
        await sign_in(second,account)
        common=dict(host_id=host,agent_id=agent,kind="linux",target="app")
        cfg=dict(sources=[dict(common,source="allowed",readers=[uid]),dict(common,source="private",readers=[uid+1])])
        logs.CONFIG.write_text(json.dumps(cfg))
        assert (await web.get(path)).status_code==403
        assert (await api.get(path)).status_code==403
        grant=f"users/{uid}/grants/{host}"
        assert (await api.put(grant,json={"enabled":True})).status_code==204
        assert (await web.get(path)).json()==dict(sources=[dict(source="allowed",kind="linux",target="app")])
        now=utc()
        body=dict(source="allowed",start=stamp(now-timedelta(minutes=1)),stop=stamp(now),limit=1)
        assert (await web.post(path,json=dict(body,source="private"))).status_code==403
        assert (await web.post(path,json=body,headers={"X-CSRF-Token":""})).status_code==403
        for changes in (dict(path="x"),dict(keyword=".*"),dict(keyword="x"*65),dict(keyword="a\nb"),
                        dict(limit=51),dict(stop=stamp(now+timedelta(hours=1))),dict(ai=True),
                        dict(cursor={"index":2}),dict(command="bad")):
            assert (await web.post(path,json=dict(body,**changes))).status_code==422
        assert (await web.post(path+"/preview",json=body)).status_code in (404,405)
        async def create(data):
            return (await web.post(path,json=data)).raise_for_status().json()["read_id"]
        rid,dup=await asyncio.gather(create(body),create(body))
        assert rid==dup
        claim="agent/read-requests/claim"
        selection={"type":"logs.search"}
        for kind in ("logs.tail","containers.list","processes.list"):
            assert (await reader.post(claim,json={"type":kind})).status_code==204
        assert (await reader.post(claim,json=selection,headers=other)).status_code==204
        replies=await asyncio.gather(reader.post(claim,json=selection),reader.post(claim,json=selection))
        assert sorted(r.status_code for r in replies)==[200,204]
        job=next(r.json() for r in replies if r.status_code==200)
        assert job["params"]["target"]=="app" and job["read_id"]==rid
        row=dict(at=stamp(now-timedelta(seconds=1)),position=5,level="error",message="password=private-marker")
        cursor=dict(index=1,end=123,fingerprint="a"*64)
        data=dict(status="ok",lease_id=job["lease_id"],observed_at=stamp(now),partial=False,cursor=cursor,items=[row])
        url=f"agent/read-requests/{rid}/log-page"
        assert (await reader.post(url,json=data,headers=other)).status_code==404
        for bad in (dict(items=[row,row]),dict(items=[dict(row,at=stamp(now))]),dict(cursor=dict(cursor,index=2)),
                    dict(items=[dict(row,raw="raw")])):
            assert (await reader.post(url,json=dict(data,**bad))).status_code==422
        assert (await reader.post(url,json=dict(data,raw="x"*66000))).status_code==413
        for _ in range(2):
            assert (await reader.post(url,json=data)).status_code==204
        assert (await reader.post(url,json=dict(data,partial=True))).status_code==409
        result=(await web.get(path+"/"+rid)).json()
        assert result["has_more"] and "cursor" not in result and result["items"][0]["message"]=="[已脱敏]"
        assert "private-marker" not in str(runtime_reads._cache)
        assert (await second.get(path+"/"+rid)).status_code==404
        assert (await second.post(path,json={"after":rid})).status_code==404
        assert (await web.post(f"hosts/{new_id()}/logs",json={"after":rid})).status_code==404
        # 同一来源在复核上一页与建单之间被重新登记，不得沿用旧游标。
        from unittest.mock import patch
        allowed=logs.sources(host)
        changed={"allowed":allowed["allowed"].model_copy(update={"target":"other"})}
        with patch.object(logs,"sources",side_effect=[allowed,changed]):
            assert (await web.post(path,json={"after":rid})).status_code==403
        next_id=await create({"after":rid})
        pending=(await reader.post(claim,json=selection)).raise_for_status().json()
        assert pending["params"]["cursor"]==cursor and pending["read_id"]==next_id
        assert (await reader.post(f"agent/read-requests/{next_id}/log-page",
            json=dict(data,lease_id=pending["lease_id"],cursor=None))).status_code==422
        cfg["sources"][0]["target"]="different"
        logs.CONFIG.write_text(json.dumps(cfg))
        assert (await web.get(path+"/"+rid)).status_code==403
        assert (await web.post(path,json={"after":rid})).status_code==403
        assert (await reader.post(f"agent/read-requests/{next_id}/log-page",
            json=dict(data,lease_id=pending["lease_id"],cursor=None))).status_code==403
        assert (await api.put(grant,json={"enabled":False})).status_code==204
        assert (await web.get(path)).status_code==403
        with engine.connect() as db:
            assert "private-marker" not in str(db.execute(text("SELECT * FROM runtime_reads WHERE user_id=:uid"),dict(uid=uid)).all())
            assert "private-marker" not in str(db.execute(text("SELECT * FROM audit_events WHERE actor_id=:uid"),dict(uid=uid)).all())
