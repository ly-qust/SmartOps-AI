"""正式 API + 本机 HTTPS 模型替身 + Edge + 低权 WSL 真实命令。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import ssl
import time

import httpx
from sqlalchemy import text

from app import command_model as model, database, runtime_reads as runtime
from app.main import app
from tests.isolated_nginx import api_server, ROOT
from tests.isolated_web_ps import synthetic_pcm
from tests.safe_browser import checked_browser
from tests.test_fixed_ps import linux
from tests.test_sites import server
from tests.test_snapshot_concurrency import binding


def test_product(isolated_mysql,monkeypatch,tmp_path):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    monkeypatch.syspath_prepend(str(ROOT/"agent"))
    from smartops_agent import runtime_reader
    monkeypatch.setattr(runtime_reader.fixed_ps,"collect",linux)
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"runtime.json")
    monkeypatch.setenv("SMARTOPS_LOCAL_SPEECH","1")
    tls = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
    seen = []

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            message = req["messages"][1]["content"]
            seen.append(message)
            name = next(name for hint,name in (("开机","get_uptime"),("硬盘","get_disk_usage"),
                ("内存","get_memory_usage"),("监听","list_listening_ports"),("进程","list_processes")) if hint in message)
            answer = dict(role="assistant",tool_calls=[dict(type="function",index=0,
                function=dict(name=name,arguments="{}"))])
            body = json.dumps(dict(model=model.MODEL,choices=[dict(index=0,message=answer,finish_reason="tool_calls")],
                              usage=dict(prompt_tokens=250,completion_tokens=20,total_tokens=270))).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with server(ThreadingHTTPServer,Fixture,True) as fixture, api_server(monkeypatch) as (url,account):
        @asynccontextmanager
        async def loopback():
            reader,writer = await asyncio.open_connection("127.0.0.1",fixture.server_port,ssl=tls)
            try:
                yield reader,writer
            finally:
                writer.close()

        monkeypatch.setattr(model.qwen_transport,"connect",loopback)
        provider = model.Provider(account["login"],6,10,"fixture-only")
        provider.allow_transcript=True
        provider.label = "模拟模型 · 本机 HTTPS"
        monkeypatch.setattr(app.state,"command_model",provider,raising=False)
        with isolated_mysql.begin() as db:
            uid = db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
            aid,hid,credentials = binding(db)
            host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
            agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
        source = dict(host_id=host,agent_id=agent,readers=[uid])
        runtime.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
            dict(source,operation=k) for k in runtime.COMMANDS if k!=runtime.PS])))
        identity = {"token":credentials["Authorization"].split()[1]}
        payload = json.dumps(dict(account,url=url,host=host,mode="product",pcm=synthetic_pcm(),free_pcm=synthetic_pcm(free=True))).encode()
        with httpx.Client(base_url=url+"/api/v1/",verify=tls,trust_env=False) as reader,ThreadPoolExecutor(1) as pool:
            task = pool.submit(checked_browser,"commands",input=payload,timeout=95)
            while not task.done():
                for kind in runtime.COMMANDS:
                    if task.done() or runtime_reader.poll(reader,identity,kind,[kind]):
                        break
                time.sleep(.4)
            task.result()
        assert len(seen)==6 and seen[4]==model.TOOLS[runtime.PS][1]
        assert seen[5]=="可以帮忙看看这台机器还有多少内存吗"
