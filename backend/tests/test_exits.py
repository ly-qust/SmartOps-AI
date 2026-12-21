"""容器退出监测的权限、并发重放与判定。仅使用隔离 MySQL。"""
import asyncio
import time
from datetime import timedelta
import json

import httpx
from sqlalchemy import text

from app import containers, exits
from app.main import app
from app.security import new_id, stamp, issue
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def test_exit_protocol(isolated_mysql, admin_session, monkeypatch, tmp_path):
    monkeypatch.setattr(containers,"CONFIG",tmp_path/"container-sources.json")
    monkeypatch.setattr(exits,"CONFIG",tmp_path/"exit.json")
    asyncio.run(exercise(isolated_mysql,admin_session,monkeypatch))


async def exercise(engine, admin, patch):
    _, cookies, headers = admin
    with engine.begin() as db:
        aid,hid,credentials = binding(db)
        aid2,hid2,other = binding(db)
        host2=db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid2))
        agent2=db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid2))
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    opts = dict(transport=httpx.ASGITransport(app=app,client=("127.0.0.32",1234)),base_url="https://localhost/api/v1/")
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers={"Origin":"https://127.0.0.1:15173"}) as web,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        account = dict(login=new_id(),password=issue())
        uid = (await api.post("users",json=dict(account,role="viewer"))).raise_for_status().json()["id"]
        await sign_in(web,account)
        path = f"hosts/{host}/container-exits"
        assert (await web.get(path)).status_code == 403
        cfg = dict(host_id=host, agent_id=agent, ids=["a"*64], readers=[uid])
        containers.CONFIG.write_text(json.dumps(dict(sources=[cfg])))
        assert (await api.get(path)).status_code == 403
        assert (await web.get(path)).status_code == 403
        grant = f"users/{uid}/grants/{host}"
        assert (await api.put(grant,json={"enabled":True})).status_code == 204
        assert (await api.put(grant,json={"enabled":False})).status_code==204
        ns=time.time_ns()
        at=exits.instant(ns)
        cid="a"*64
        rule=dict(host_id=host,agent_id=agent,id=cid,since=stamp(at-timedelta(minutes=5)),
                  expected=True,plans=[dict(start=stamp(at-timedelta(seconds=2)),stop=stamp(at))])
        def save():
            exits.CONFIG.write_text(json.dumps(dict(rules=[rule])))
        save()
        row=dict(id=cid,died_ns=ns,exit_code=0,operation="kill",operation_ns=ns-100)
        planned=dict(row,died_ns=ns-1_000_000_000,operation=None,operation_ns=None,exit_code=137)
        body=dict(ids=[cid],status="ok",sampled_ns=ns,events=[row,planned])
        post="agent/container-exits"
        assert (await reader.post(post,json=body,headers=other)).status_code==403
        assert (await reader.post(post,json=dict(body,ids=["b"*64],events=[]))).status_code==403
        assert (await reader.post(post,json=dict(body,sampled_ns=ns+10**11))).status_code==422
        for bad in [dict(command="stop"),dict(events=[dict(row,plan=True)]),dict(events=[row,row]),
                    dict(events=[dict(row,operation_ns=ns)]),dict(status="restricted"),dict(events=[dict(row,exit_code=True)])]:
            assert (await reader.post(post,json=dict(body,**bad))).status_code==422
        assert (await reader.post(post,json=dict(body,raw="x"*66000))).status_code==413
        # 不同主机即使全 ID 和纳秒时刻一致也各自留痕。同一绑定的并发重放只入库一次。
        containers.CONFIG.write_text(json.dumps(dict(sources=[cfg,dict(cfg,host_id=host2,agent_id=agent2)])))
        exits.CONFIG.write_text(json.dumps(dict(rules=[rule,dict(rule,host_id=host2,agent_id=agent2)])))
        replies=list(await asyncio.gather(reader.post(post,json=body),reader.post(post,json=body),
                                          reader.post(post,json=body,headers=other)))
        assert replies.pop().raise_for_status().json()["inserted"]==2
        assert sorted(r.raise_for_status().json()["inserted"] for r in replies)==[0,2]
        assert (await reader.post(post,json=dict(body,events=[dict(row,exit_code=17)]))).status_code==409
        assert (await api.get(path)).status_code==403
        assert (await web.get(path)).status_code==403
        assert (await api.put(grant,json={"enabled":True})).status_code==204
        results=(await web.get(path)).raise_for_status().json()
        assert results["status"]=="ok"
        assert [e["verdict"] for e in results["items"]]==["unexpected","planned"]
        assert results["items"][0]["operation"]=="kill" and results["items"][1]["plan_stop"]==stamp(at)
        rule["expected"]=False
        save()
        assert (await reader.post(post,json=dict(body,sampled_ns=ns+5,events=[dict(row,died_ns=ns+1)]))).json()["inserted"]==1
        assert (await reader.post(post,json=dict(body,sampled_ns=ns+10,status="unavailable",events=[]))).status_code==200
        assert (await reader.post(post,json=body)).json()["inserted"]==0
        results=(await web.get(path)).json()
        assert results["status"]=="unavailable" and [e["verdict"] for e in results["items"]]==["unknown","unexpected","planned"]
        patch.setattr(exits,"utc",lambda:at+timedelta(seconds=76))
        assert (await web.get(path)).json()["status"]=="stale"
        assert (await api.put(grant,json={"enabled":False})).status_code==204
        assert (await web.get(path)).status_code==403
        assert (await api.put(grant,json={"enabled":True})).status_code==204
        # 登记起点变化后，旧事件即使仍在表中也不可见。
        rule["since"]=stamp(at+timedelta(seconds=1))
        save()
        assert (await web.get(path)).json()["items"]==[]
        containers.CONFIG.write_text('{"sources":[]}')
        assert (await reader.post(post,json=body)).status_code==403
        assert (await api.post("agents/"+agent+"/revoke")).status_code==204
        assert (await reader.post(post,json=body)).status_code==401
