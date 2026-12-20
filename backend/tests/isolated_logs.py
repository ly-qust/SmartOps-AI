"""单独运行。回环 Nginx + 真实 Agent 读取 + HTTPS + MySQL + Edge。"""
import asyncio
import json
import os
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from sqlalchemy import text

from app import database, egress, log_reads, site_worker
from app.security import new_id
from tests.isolated_nginx import ROOT, api_server, proxy
from tests.test_sites import server


class Fault(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        if self.server.delay and self.headers.get('X-Request-ID') != self.server.other:
            self.server.delay=False
            self.server.waiting.set()
            time.sleep(1.6)
        try:
            self.send_response(503)
            self.end_headers()
        except ConnectionError:
            pass


async def monitor(folder, upstream, port):
    # 同一位置同一秒内有另一请求。原探测先超时，再换标识重试。
    marker=folder/'maintenance'
    marker.touch()
    upstream.delay=True
    upstream.waiting=threading.Event()
    upstream.other=new_id()
    start=time.monotonic()
    pk,=site_worker.due()
    task=asyncio.create_task(site_worker.check(pk))
    assert await asyncio.to_thread(upstream.waiting.wait,4)
    async with httpx.AsyncClient(trust_env=False) as other:
        assert (await other.get(f'http://127.0.0.1:{port}/',headers={'X-Request-ID':upstream.other})).status_code==503
    await task
    (folder/'anonymous').touch()
    await asyncio.sleep(max(0,start+10.1-time.monotonic()))
    await site_worker.check(pk)
    marker.unlink()
    (folder/'anonymous').unlink()
    await asyncio.sleep(max(0,start+20.1-time.monotonic()))
    await site_worker.check(pk)


def test_log_evidence(isolated_mysql,monkeypatch):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    from agent.smartops_agent.log_reader import poll
    target=egress.load().targets[os.environ['SMARTOPS_UPSTREAM_ALIAS']]
    with TemporaryDirectory(dir=database.PRIVATE) as tmp, server(ThreadingHTTPServer,Fault) as upstream:
        folder=Path(tmp)
        with proxy(folder,target,upstream.server_port) as (port,_), api_server(monkeypatch) as (url,account):
            monkeypatch.setattr(egress,'CONFIG',folder/'sites.json')
            monkeypatch.setattr(log_reads,'CONFIG',folder/'source.json')
            peer=dict(host='127.0.0.1',ips=['127.0.0.1'],port=port,location='isolated',scheme='http')
            egress.CONFIG.write_text(json.dumps(dict(targets=dict(nginx=peer))))
            ctx=ssl.create_default_context(cafile=str(database.PRIVATE/'tls/ca.pem'))
            opts=dict(base_url=url+'/api/v1/',verify=ctx,trust_env=False)
            with httpx.Client(**opts,headers={'Origin':url}) as web, httpx.Client(**opts) as agent:
                web.headers['X-CSRF-Token']=web.post('session',json=account).raise_for_status().json()['csrf']
                host=web.post('hosts',json=dict(name='nginx-lab',scope='vm')).raise_for_status().json()['id']
                ticket=web.post(f'hosts/{host}/enrollments').raise_for_status().json()['enrollment']
                identity=agent.post('agents/register',headers={'Authorization':'Enrollment '+ticket},
                    json=dict(hostname='isolated-entry',os='Windows',version='0.1.0')).raise_for_status().json()
                pid=web.post('probes',json=dict(name='入口关联演练',endpoint='nginx',hosts=[host],
                    rule=dict(interval_s=10,timeout_s=1,failures=1,successes=1))).raise_for_status().json()['id']
                with isolated_mysql.connect() as db:
                    uid=db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
                cfg=dict(source='entry',probe_id=pid,agent_id=identity['agent_id'],host_id=host,readers=[uid])
                log_reads.CONFIG.write_text(json.dumps(cfg))
                asyncio.run(monitor(folder,upstream,port))
                path=folder/'logs/access.log'
                checks=web.get('checks',params=dict(pid=pid)).raise_for_status().json()['items']
                first,second,third=checks
                assert [r['incident_id'] for r in checks]==[1,1,1]
                assert [r['phase'] for r in checks]==['fired','during','recovered']
                assert [a['reason'] for a in first['attempts']]==['timeout','http_status']
                assert first['final_request_id']!=first['attempts'][0]['request_id']
                raw=path.read_text()
                assert upstream.other in raw and first['final_request_id'] in raw
                assert first['attempts'][0]['request_id']+' 499 -' in raw
                assert second['final_request_id'] not in raw and third['final_request_id'] in raw
                print('real attempts',[[a['reason'] for a in c['attempts']] for c in checks],flush=True)
                stop=threading.Event()
                errors=[]
                def reader():
                    try:
                        while not stop.wait(.3):
                            poll(agent,identity,'entry',path)
                    except Exception as e:
                        errors.append(type(e).__name__)
                thread=threading.Thread(target=reader)
                thread.start()
                try:
                    manual=os.environ.get('SMARTOPS_HANDS_ON')=='1'
                    subprocess.run(['node','e2e/log-evidence.cjs'],cwd=ROOT/'frontend',check=True,
                                   input=json.dumps(dict(account,url=url)).encode(),timeout=650 if manual else 85)
                finally:
                    stop.set()
                    thread.join(10)
                    assert not errors and not thread.is_alive(),errors
                if manual:
                    print('Manual session ended. No automatic learning or acceptance verdict.')
                    return
                items=web.get('checks',params=dict(pid=pid)).raise_for_status().json()['items']
                assert [i['upstream_status'] for i in items]==[503,None,200]
                with isolated_mysql.connect() as db:
                    print(db.execute(text("SELECT outcome,matches,upstream FROM log_reads ORDER BY created_at")).all())
                    assert db.scalar(text('SELECT count(*) FROM alerts WHERE recovered_at IS NOT NULL'))==1
                log_reads.CONFIG.write_text(json.dumps(dict(cfg,readers=[uid+1])))
                hidden=web.get('checks',params=dict(pid=pid)).raise_for_status().json()
                assert not hidden['source'] and not any(i['upstream_status'] or i['log_ref'] for i in hidden['items'])
                web.delete('session').raise_for_status()
