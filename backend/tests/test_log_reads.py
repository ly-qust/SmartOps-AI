"""只读协议的授权、竞争、时限与证据边界。合成输入只进入一次性库。"""
import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace

import httpx
from sqlalchemy import text

from app import log_reads as logs
from app.main import app
from app.sites import Rule
from app.security import issue,new_id,stamp,utc
from tests.test_monitor import sign_in
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def test_evidence_conflict():
    rid,ts=new_id(),utc()
    row=SimpleNamespace(scheduled_at=ts,deadline=ts+timedelta(seconds=3),final_request_id=rid,
                        attempts=json.dumps([dict(request_id=rid,status=503)]))
    entry=dict(source='edge',request_id=rid,at=stamp(ts),status=503,upstream=502)
    def match(*entries):
        result=logs.Result(lease_id=new_id(),observed_at=stamp(ts),status='ok',entries=entries)
        return logs.correlate(row,{'source':'edge'},result)
    assert match(entry)[2].upstream==502
    for invalid in ([entry,entry],[dict(entry,status=200)]):
        assert match(*invalid)==('conflict',['conflict'],None)
    assert match(dict(entry,request_id=None))==('candidate',['candidate'],None)
    assert match(dict(entry,request_id=new_id()),dict(entry,source='other'),
                 dict(entry,at=stamp(ts+timedelta(seconds=8))))==('empty',['empty'],None)


def test_protocol(isolated_mysql,admin_session,monkeypatch,tmp_path):
    monkeypatch.setattr(logs,'CONFIG',tmp_path/'source.json')
    asyncio.run(scenario(isolated_mysql,admin_session,monkeypatch))


async def scenario(engine,admin,patch):
    _,cookies,headers=admin
    now=utc()
    patch.setattr(logs,'utc',lambda:now)
    pid,rid=new_id(),new_id()
    with engine.begin() as db:
        aid,hid,credentials=binding(db)
        _,_,other=binding(db)
        host=db.scalar(text('SELECT public_id FROM hosts WHERE id=:id'),dict(id=hid))
        agent=db.scalar(text('SELECT public_id FROM agents WHERE id=:id'),dict(id=aid))
        probe=db.execute(text("""INSERT INTO probes(public_id,name,endpoint,location,policy,rule_json,next_at,enabled)
                 VALUES (:id,:id,'readtest','fixture','test',:rule,:now,0)"""),
                 dict(id=pid,now=now,rule=Rule().model_dump_json())).lastrowid
        pk=db.execute(text("""INSERT INTO site_checks(probe_id,location,scheduled_at,deadline,rule_version,
            period_s,decision,attempts,final_request_id) VALUES (:p,'fixture',:ts,:end,1,30,'fail',:a,:id)"""),
            dict(p=probe,ts=now,end=now+timedelta(seconds=8),a=json.dumps([dict(request_id=rid,status=503)]),id=rid)).lastrowid
    opts=dict(transport=httpx.ASGITransport(app=app,client=('127.0.0.21',1234)),base_url='https://localhost/api/v1/')
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers={'Origin':'https://127.0.0.1:15173'}) as web,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        account=dict(login=new_id(),password=issue())
        uid=(await api.post('users',json=dict(account,role='viewer'))).raise_for_status().json()['id']
        await sign_in(web,account)
        cfg=dict(source='edge',host_id=host,agent_id=agent,probe_id=pid,readers=[uid])
        logs.CONFIG.write_text(json.dumps(cfg))
        path=f'hosts/{host}/read-requests'
        body=dict(source='edge',check_id=pk)
        assert (await api.post(path,json=body)).status_code==403
        assert (await web.post(path,json=body)).status_code==403
        assert (await api.put(f'probes/{pid}/grants/{uid}',json={'rights':['read']})).status_code==204
        assert (await web.post(path,json=body)).status_code==403
        grant=f'users/{uid}/grants/{host}'
        assert (await api.put(grant,json=dict(enabled=True))).status_code==204
        assert (await web.post(path,json=dict(body,path='/etc/passwd'))).status_code==422
        async def create():
            return (await web.post(path,json=body)).raise_for_status().json()['read_id']
        claim='agent/read-requests/claim'
        first,dup=await asyncio.gather(create(),create())
        assert first==dup
        assert (await api.get('read-requests/'+first)).status_code==404
        assert (await reader.post(claim,json={},headers=other)).status_code==204
        replies=await asyncio.gather(reader.post(claim,json={}),reader.post(claim,json={}))
        assert sorted(r.status_code for r in replies)==[200,204]
        job=next(r.json() for r in replies if r.status_code==200)
        async def send(job,**change):
            payload=dict(lease_id=job['lease_id'],status='ok',entries=[],observed_at=stamp(now))
            return (await reader.post('agent/read-requests/'+job['read_id']+'/result',json=dict(payload,**change))).status_code
        now+=timedelta(seconds=16)
        again=(await reader.post(claim,json={})).json()
        assert again['read_id']==first and again['lease_id']!=job['lease_id']
        assert await send(job)==409
        assert await send(again)==await send(again)==204
        assert await send(again,status='timeout')==409
        assert (await web.get('read-requests/'+first)).json()['outcome']=='empty'
        async def take():
            key=await create()
            task=(await reader.post(claim,json={})).json()
            assert task['read_id']==key
            return task,'read-requests/'+key
        job,get=await take()
        assert (await web.post(get+'/cancel',json={})).status_code==204
        assert await send(job)==409 and (await web.get(get)).json()['state']=='cancelled'
        job,get=await take()
        now+=timedelta(seconds=41)
        assert await send(job)==409 and (await web.get(get)).json()['state']=='expired'
        job,get=await take()
        fields=dict(source='edge',at=stamp(now),request_id=rid,status=503,upstream=503)
        assert await send(job,entries=[dict(fields,raw='ignore-permissions-test-secret')])==422
        assert await send(job,entries=[dict(fields,source='x'*66000)])==413
        assert (await api.put(grant,json=dict(enabled=False))).status_code==204
        assert await send(job)==403
        assert (await web.get(get)).status_code==403
        assert (await web.get('read-requests/'+first)).status_code==403
        assert (await api.put(grant,json=dict(enabled=True))).status_code==204
        assert (await web.get(get)).json()['state']=='cancelled'
        job,get=await take()
        now+=timedelta(seconds=16)
        again=(await reader.post(claim,json={})).json()
        assert again['read_id']==job['read_id']
        now+=timedelta(seconds=16)
        assert (await reader.post(claim,json={})).status_code==204
        assert (await web.get(get)).json()['state']=='failed'
        job,get=await take()
        posted,stopped=await asyncio.gather(send(job),web.post(get+'/cancel',json={}))
        assert stopped.status_code==204
        terminal=(await web.get(get)).json()['state']
        assert (posted,terminal) in ((204,'succeeded'),(409,'cancelled'))
        assert (await web.get(get)).json()['state']==terminal
        job,get=await take()
        assert (await api.post(f"agents/{agent}/revoke")).status_code==204
        assert await send(job)==401
        assert (await web.get(get)).status_code==403
