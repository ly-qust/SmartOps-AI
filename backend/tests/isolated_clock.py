"""显式单独运行。约 150 秒墙钟验证，网络目标与 SMTP 信箱均限回环。"""
import asyncio
import socketserver
import time
from http.server import ThreadingHTTPServer

import httpx
from sqlalchemy import text

from app import egress, site_worker
from app.main import app
from tests.test_revocation import admin_session
from tests.test_sites import Website, Receiver, config, server


def test_clock(isolated_mysql,admin_session,monkeypatch,tmp_path):
    assert isolated_mysql is not None
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"sites.json")
    with server(ThreadingHTTPServer,Website,True) as web,server(socketserver.ThreadingTCPServer,Receiver) as mail:
        config(egress.CONFIG,web,mail)
        asyncio.run(scenario(isolated_mysql,admin_session,web,mail))


async def scenario(db,session,web,mail):
    _,cookies,headers=session
    async with httpx.AsyncClient(base_url="https://localhost/api/v1/",cookies=cookies,headers=headers,
            transport=httpx.ASGITransport(app=app)) as api:
        pid=(await api.post("probes",json=dict(name="clock",endpoint="demo",route="inbox",rule={}))).raise_for_status().json()["id"]
        start=time.monotonic()
        task=asyncio.create_task(site_worker.run())
        try:
            for index in range(6):
                while time.monotonic()-start<index*30+13:
                    await asyncio.sleep(.5)
                    checks=(await api.get("checks",params={"pid":pid})).raise_for_status().json()["items"]
                    if len(checks)>index and checks[index]["decision"]!="pending":
                        break
                assert len(checks)==index+1
                assert checks[index]["decision"]==("fail" if index<4 else "ok")
                events=(await api.get("alerts")).json()["items"]
                print(index,round(time.monotonic()-start,2),checks[index]["decision"],len(events),flush=True)
                assert len(events)==int(index>=2)
                if index==2:
                    path="alerts/"+str(events[0]["id"])
                    for action in ("ack","note","close"):
                        assert (await api.post(path+"/"+action,json={"note":"local exercise"})).status_code==204
                if index==3:
                    assert events[0]["handling"]=="closed" and not events[0]["recovered_at"]
                    web.code=200
                if index in (2,5):
                    for _ in range(10):
                        if len(mail.messages)==(1 if index==2 else 2):
                            break
                        await asyncio.sleep(.5)
                    assert len(mail.messages)==(1 if index==2 else 2)
            assert events[0]["recovered_at"]==checks[5]["scheduled_at"]
            assert len(set(web.ids))==10
            with db.connect() as conn:
                plan=conn.execute(text("""EXPLAIN SELECT * FROM site_checks WHERE probe_id=1
                    AND scheduled_at>=UTC_TIMESTAMP()-INTERVAL 60 SECOND AND scheduled_at<UTC_TIMESTAMP()
                    ORDER BY scheduled_at,id LIMIT 1000""")).mappings().one()
                print("range",plan.type,plan["key"],"mailbox",len(mail.messages))
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
