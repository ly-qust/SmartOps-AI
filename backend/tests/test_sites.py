"""仅一次性库。真实回环 HTTP/TLS 和 SMTP，计划时间在测试进程中推进。"""
import asyncio
import json
import socketserver
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import text

from app import egress,site_worker as worker,site_mail
from app.database import PRIVATE
from app.main import app
from app.security import new_id,utc,issue
from tests.test_revocation import admin_session
from tests.test_monitor import sign_in


class Website(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.ids.append(self.headers["X-Request-ID"])
        if self.server.delay:
            self.server.delay=False
            time.sleep(1.4)
            return
        self.send_response(self.server.code)
        if self.server.code==302:
            self.send_header("Location","/elsewhere")
        self.end_headers()

    def log_message(self,*args):
        pass


class Receiver(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        self.wfile.write(b"220 localhost\r\n")
        while line:=self.rfile.readline(2048):
            if line.startswith(b"data") or line.startswith(b"DATA"):
                self.wfile.write(b"354 ready\r\n")
                lines = []
                while (part:=self.rfile.readline(4096)) and part!=b".\r\n":
                    lines.append(part)
                if not part:
                    return
                self.server.messages.append(BytesParser(policy=policy.default).parsebytes(b"".join(lines)))
            self.wfile.write(b"250 OK\r\n")


@contextmanager
def server(kind,handler,tls=False,*,port=0):
    with kind(("127.0.0.1",port),handler) as service:
        if tls:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(PRIVATE/"tls/server.pem",PRIVATE/"tls/server.key")
            service.socket=ctx.wrap_socket(service.socket,server_side=True)
        service.ids,service.messages,service.code,service.delay=[],[],503,False
        thread=threading.Thread(target=service.serve_forever,daemon=True)
        thread.start()
        try:
            yield service
        finally:
            service.shutdown()
            thread.join()


def config(path,web,mail,tls=True):
    peer=dict(host="127.0.0.1",ips=["127.0.0.1"])
    target=dict(peer,location="lab",scheme="https" if tls else "http",
                ca=str(PRIVATE/"tls/ca.pem"),port=web.server_port)
    route=dict(peer,mode="local",sender="ops@example.invalid",recipient="demo@example.invalid",
               port=mail.server_address[1])
    path.write_text(json.dumps(dict(targets={"demo":target,"second":dict(target,path="/two")},
                                    mail={"inbox":route})))
    return target


def test_real_http(tmp_path,monkeypatch):
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"sites.json")
    with server(ThreadingHTTPServer,Website) as web:
        target=config(egress.CONFIG,web,web,False)
        task=dict(endpoint="demo",policy=egress.load().targets["demo"].identity(),
                  rule=dict(retries=1,codes=[200],timeout_s=1))
        web.delay=True
        runs=asyncio.run(egress.probe(task))
        assert [r["reason"] for r in runs]==["timeout","http_status"]
        assert len(set(web.ids))==2 and web.ids==[r["request_id"] for r in runs]
        web.code=302
        assert asyncio.run(egress.probe(task))[0]["reason"]=="redirect" and len(web.ids)==3
        with pytest.raises(egress.Denied):
            egress.approved(egress.Endpoint(**target),[(0,0,0,0,(ip,80)) for ip in ("127.0.0.1","127.0.0.2")])
        target["ips"]=["127.0.0.2"]
        egress.CONFIG.write_text(json.dumps({"targets":{"demo":target}}))
        task["policy"]=egress.load().targets["demo"].identity()
        assert asyncio.run(egress.probe(task))[0]["reason"]=="policy" and len(web.ids)==3


def test_config_atomic(tmp_path,monkeypatch):
    from app.site_config import install
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"active.json")
    candidate=tmp_path/"input.json"
    candidate.write_text('{"targets":{}}')
    install(candidate,True)
    old=egress.CONFIG.read_bytes()
    for invalid in ('{"mail":{"bad":{}}}', '{"targets":{"bad":{"host":"bad@host"}}}', '{'):
        candidate.write_text(invalid)
        with pytest.raises(SystemExit):
            install(candidate,True)
        assert egress.CONFIG.read_bytes()==old


def test_tls_refusal_and_config_revocation(tmp_path,monkeypatch):
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"sites.json")
    with server(ThreadingHTTPServer,Website,True) as web:
        target=config(egress.CONFIG,web,web)
        target.pop("ca")
        egress.CONFIG.write_text(json.dumps({"targets":{"demo":target}}))
        task=dict(endpoint="demo",policy=egress.load().targets["demo"].identity(),
                  rule=dict(retries=0,codes=[200],timeout_s=3))
        assert asyncio.run(egress.probe(task))[0]["reason"]=="tls"
        egress.CONFIG.write_text("{}")
        assert asyncio.run(egress.probe(task))[0]["reason"]=="policy"
        assert not web.ids


def test_incident(isolated_mysql,admin_session,monkeypatch,tmp_path):
    if isolated_mysql is None:
        pytest.skip("disposable database only")
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"sites.json")
    with server(ThreadingHTTPServer,Website,True) as web, server(socketserver.ThreadingTCPServer,Receiver) as mail:
        config(egress.CONFIG,web,mail)
        asyncio.run(scenario(isolated_mysql,admin_session,monkeypatch,web,mail))


async def scenario(engine,session,patch,web,mail):
    _,cookies,headers=session
    transport=httpx.ASGITransport(app=app,client=("127.0.0.9",8000))
    url="https://localhost/api/v1/"
    async with (httpx.AsyncClient(transport=transport,base_url=url,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(transport=transport,base_url=url,headers={"Origin":"https://127.0.0.1:15173"}) as op):
        account=dict(login=new_id(),password=issue())
        uid=(await api.post("users",json=dict(account,role="operator"))).json()["id"]
        await sign_in(op,account)
        host=(await api.post("hosts",json=dict(name=new_id(),scope="vm"))).json()["id"]
        body=dict(name="M2-fixture",hosts=[host],endpoint="demo",route="inbox",rule={})
        assert (await op.post("probes",json=body)).status_code==403
        assert (await api.post("probes",json=dict(body,route="invalid"))).status_code==422
        pid=(await api.post("probes",json=body)).raise_for_status().json()["id"]
        assert (await op.get("probes")).json()["items"]==[]
        grant=f"probes/{pid}/grants/{uid}"
        assert (await api.put(grant,json=dict(rights=["read","ack","note","close"]))).status_code==204
        assert (await op.put(f"probes/{pid}/rule",json={})).status_code==403
        assert (await api.put(f"probes/{pid}/rule",json=dict(retries=2,timeout_s=15))).status_code==422
        assert (await api.put(f"probes/{pid}/rule",json={})).status_code==204
        with engine.connect() as db:
            pk,start=db.execute(text("SELECT id,next_at FROM probes WHERE public_id=:pid"),dict(pid=pid)).one()
        now=start
        patch.setattr(worker,"utc",lambda:now)
        patch.setattr(site_mail,"utc",lambda:now)
        async def tick(seconds):
            nonlocal now
            now=start+timedelta(seconds=seconds)
            await asyncio.gather(worker.check(pk),worker.check(pk))
        for t in [0,30,60,90]:
            await tick(t)
        assert len(web.ids)==len(set(web.ids))==8
        rows=(await op.get("alerts")).json()["items"]
        assert len(rows)==1 and rows[0]["fired_at"]==worker_stamp(start,60)
        aid=rows[0]["id"]
        assert rows[0]["version"]==2
        assert (await api.put(f"probes/{pid}/rule",json={})).status_code==409
        assert site_mail.deliver()=="accepted"
        for action in ("ack","note","close"):
            assert (await op.post(f"alerts/{aid}/{action}",json={"note":"测试说明"})).status_code==204
        await tick(120)
        web.code=200
        await tick(150)
        now=start+timedelta(seconds=180)
        late=worker.claim(pk)
        attempts=await egress.probe(late)
        now+=timedelta(seconds=9)
        worker.complete(late,attempts)
        await tick(210)
        assert not (await op.get("alerts")).json()["items"][0]["recovered_at"]
        await tick(240)
        event=(await op.get("alerts")).json()["items"][0]
        assert event["good_at"]==worker_stamp(start,210) and event["recovered_at"]==worker_stamp(start,240)
        assert event["handling"]=="closed" and site_mail.deliver()=="accepted"
        assert site_mail.deliver() is None and len(mail.messages)==2
        assert "故障" in mail.messages[0]["Subject"] and "恢复" in mail.messages[1]["Subject"]
        now=start+timedelta(seconds=270)
        old=worker.claim(pk)
        now+=timedelta(seconds=39)
        worker.complete(old,attempts)
        query=dict(pid=pid,start=worker_stamp(start,0),end=worker_stamp(start,300))
        history=(await op.get("checks",params=query)).raise_for_status().json()
        checks=history["items"]
        assert len(checks)==10 and not history["hosts"]
        assert checks[6]["late"]=="history" and checks[6]["decision"]=="unknown"
        assert checks[-1]["late"]=="rejected" and not checks[-1]["attempts"]
        assert checks[0]["final_request_id"]==web.ids[1]
        assert len((await op.get(f"alerts/{aid}")).json()["events"])==5
        assert (await api.put(f"probes/{pid}/mail",json={"route":"bad"})).status_code==422
        plans=(await api.get("probes")).raise_for_status().json()["items"]
        assert next(p for p in plans if p["id"]==pid)["route"]=="inbox"
        # 精确截止仍判定，D+I 仅记历史。后续调度缺口不能触发恢复。
        now=start+timedelta(seconds=309)
        worker.claim(pk)
        now=start+timedelta(seconds=330)
        job=worker.claim(pk)
        now+=timedelta(seconds=8)
        worker.complete(job,attempts)
        now=start+timedelta(seconds=360)
        job=worker.claim(pk)
        now+=timedelta(seconds=38)
        worker.complete(job,attempts)
        now=start+timedelta(seconds=510)
        worker.claim(pk)
        with engine.connect() as db:
            results=db.execute(text("SELECT decision,late,gap_count FROM site_checks WHERE probe_id=:pk ORDER BY id DESC LIMIT 3"),
                               dict(pk=pk)).all()
            assert results==[("unknown",None,4),("unknown","history",1),("ok",None,1)]
        part=await op.get("checks",params=dict(pid=pid,start=worker_stamp(start,420),end=worker_stamp(start,500)))
        assert part.json()["gap_until"]==worker_stamp(start,480) and not part.json()["items"]
        # 邮件渠道连接失败。尝试用尽后仍可确认故障，不能伪造外部送达。
        web.code=503
        for t in (510,540,570):
            await tick(t)
        patch.setattr(site_mail,"MailConnection",lambda cfg: (_ for _ in ()).throw(ConnectionRefusedError()))
        for expected in ("retry","retry","failed"):
            assert site_mail.deliver()==expected
            now+=timedelta(seconds=12)
        current=(await op.get("alerts")).json()["items"][0]["id"]
        assert (await op.post(f"alerts/{current}/ack",json={"note":"已知悉"})).status_code==204
        receipt=(await op.get(f"alerts/{current}")).json()["mail"][0]
        assert receipt["attempts"]==3 and receipt["state"]=="failed"
        await api.put(grant,json=dict(rights=[]))
        assert (await op.get(f"alerts/{aid}")).status_code==404
        assert not (await op.get("alerts")).json()["items"]
        assert (await op.post(f"alerts/{current}/note",json=dict(note="rejected"))).status_code==404


def worker_stamp(base,seconds):
    from app.security import stamp
    return stamp(base+timedelta(seconds=seconds))
