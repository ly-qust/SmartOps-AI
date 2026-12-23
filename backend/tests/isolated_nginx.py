"""显式授权后单独运行。独立 Nginx 只转发私有策略中的一个 HTTP 根路径。"""
import asyncio
import ipaddress
import json
import os
import socket
import socketserver
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import database, egress, site_worker
from app.admin import provision
from app.main import app
from app.security import ORIGINS, issue
from tests.test_sites import Receiver, server

ROOT = database.PRIVATE.parent


@contextmanager
def proxy(folder, target, fault_port=None):
    # 数字地址来自已批准的出口配置，禁止把任意 URL 拼进 Nginx 指令。
    ip = ipaddress.IPv4Address(target.host)
    assert target.scheme == 'http' and target.path == '/' and target.ips == [str(ip)]
    assert ip.is_private and not ip.is_loopback and target.port == 80
    exe = Path(os.environ['SMARTOPS_NGINX_EXE']).resolve(strict=True)
    assert exe.name.lower() == 'nginx.exe' and os.name == 'nt'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    (folder/'logs').mkdir()
    (folder/'temp').mkdir()
    marker = folder/'maintenance'
    if fault_port:
        # 真实 503 来自回环上游；第二次检查故意不记录请求标识。
        log = """log_format receipt '$msec entry $proof_id $status $upstream_status';
    access_log logs/access.log receipt;"""
        route = f"""set $proof_id '-';
            if ($http_x_request_id ~ "^[a-f0-9-]{{36}}$") {{ set $proof_id $http_x_request_id; }}
            if (-f anonymous) {{ set $proof_id '-'; }}
            if (-f maintenance) {{ proxy_pass http://127.0.0.1:{int(fault_port)}; }}"""
    else:
        log = """log_format receipt '$status $upstream_status $http_x_request_id';
    access_log logs/receipt.log receipt;"""
        route = "if (-f maintenance) { return 503; }"
    (folder/'nginx.conf').write_text(f"""
worker_processes 1;
events {{ worker_connections 32; }}
http {{
    {log}
    server {{
        listen 127.0.0.1:{port};
        location = / {{
            {route}
            proxy_connect_timeout 2s;
            proxy_read_timeout 2s;
            proxy_pass http://{ip}:80;
        }}
        location / {{ return 404; }}
    }}
}}
""", encoding='ascii')
    cmd = [str(exe),'-p',folder.as_posix()+'/', '-c','nginx.conf']
    opts = dict(cwd=folder,creationflags=subprocess.CREATE_NO_WINDOW)
    proc = subprocess.Popen(cmd, **opts)
    try:
        for _ in range(60):
            assert proc.poll() is None
            if (folder/'logs/nginx.pid').exists():
                break
            time.sleep(.1)
        assert int((folder/'logs/nginx.pid').read_text()) == proc.pid
        with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False) as client:
            assert client.get('/').status_code == 200
            marker.touch()
            assert client.get('/').status_code == 503
            marker.unlink()
            assert client.get('/').status_code == 200
        yield port, marker
    finally:
        if proc.poll() is None:
            subprocess.run(cmd+['-s','quit'],timeout=6,**opts)
            proc.wait(timeout=12)


def test_nginx(isolated_mysql, monkeypatch):
    assert isolated_mysql is not None and database.DB_PORT != 13306
    target = egress.load().targets[os.environ['SMARTOPS_UPSTREAM_ALIAS']]
    with TemporaryDirectory(dir=database.PRIVATE) as tmp, server(socketserver.ThreadingTCPServer,Receiver) as smtp:
        folder = Path(tmp)
        with proxy(folder,target) as (port,marker):
            peer = dict(host='127.0.0.1',ips=['127.0.0.1'])
            monkeypatch.setattr(egress,'CONFIG',folder/'sites.json')
            egress.CONFIG.write_text(json.dumps(dict(
                targets=dict(nginx=dict(peer,location='isolated',scheme='http',port=port)),
                mail=dict(inbox=dict(peer,mode='local',sender='ops@example.invalid',
                                    recipient='demo@example.invalid',port=smtp.server_address[1])))))
            run_browser(monkeypatch,marker)
        check_receipts(isolated_mysql, smtp.messages, folder/'logs/receipt.log')


@contextmanager
def api_server(monkeypatch, account=None, *, console=False):
    tls = database.PRIVATE/'tls'
    frontend = ROOT/'frontend'
    monkeypatch.setattr(app.router,'routes',app.router.routes.copy())
    directory = ROOT/'.local/console-dist' if console else frontend/'dist'
    app.mount('/',StaticFiles(directory=directory,html=True))
    api = uvicorn.Server(uvicorn.Config(app,ssl_keyfile=str(tls/'server.key'),ssl_certfile=str(tls/'server.pem'),
                         log_level='warning',proxy_headers=False,access_log=False))
    if account is None:
        account = dict(login='drill-admin',password=issue())
        provision(**account)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        url = f'https://127.0.0.1:{sock.getsockname()[1]}'
        ORIGINS.add(url)
        # Edge 结束 TLS 连接时 Windows Proactor 可能在 shutdown 抛出 10054。
        # 仅测试服务线程使用 selector；不修改原项目或调度器的事件循环。
        def serve():
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as loop:
                loop.run(api.serve(sockets=[sock]))
        thread = threading.Thread(target=serve,daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if api.started:
                    break
                time.sleep(.08)
            assert api.started
            yield url,account
        finally:
            ORIGINS.discard(url)
            api.should_exit = True
            thread.join(15)
            assert not thread.is_alive()


def run_browser(monkeypatch, marker):
    import ssl
    with api_server(monkeypatch) as (url,account):
        context=ssl.create_default_context(cafile=str(database.PRIVATE/'tls/ca.pem'))
        with httpx.Client(base_url=url+'/api/v1/',verify=context,trust_env=False,headers={'Origin':url}) as web:
            login = web.post('session',json=account).raise_for_status().json()
            web.headers['X-CSRF-Token'] = login['csrf']
            web.post('probes',json=dict(name='Nginx 入口演练',endpoint='nginx',route='inbox',
                     rule=dict(interval_s=30))).raise_for_status()
            web.delete('session').raise_for_status()
        asyncio.run(exercise(ROOT/'frontend',dict(account,url=url,marker=str(marker))))


async def exercise(frontend, data):
    # 调度器用真实时钟常驻，浏览器进程独立操作 UI。只向子进程管道传本轮账号。
    worker = asyncio.create_task(site_worker.run())
    try:
        await asyncio.to_thread(subprocess.run,['node','e2e/nginx-recovery.cjs'],cwd=frontend,
                                input=json.dumps(data).encode(),timeout=280,check=True)
    finally:
        worker.cancel()
        await asyncio.gather(worker,return_exceptions=True)


def check_receipts(engine, messages, path):
    with engine.connect() as db:
        def rows(sql):
            return db.execute(text(sql)).all()
        slots = rows('SELECT scheduled_at,decision,attempts,final_request_id FROM site_checks ORDER BY id')
        alert, = rows('SELECT first_at,fired_at,good_at,recovered_at,handling FROM alerts')
        actions = rows('SELECT action FROM alert_events ORDER BY id')
        outbox = rows('SELECT transition_name,state,attempts FROM notification_outbox ORDER BY id')
    failed = [r for r in slots if r.decision=='fail']
    assert [r.decision for r in slots] == ['ok','fail','fail','fail','fail','ok','ok']
    assert all((b.scheduled_at-a.scheduled_at).total_seconds()==30 for a,b in zip(slots,slots[1:]))
    assert alert == (failed[0][0],failed[2][0],slots[len(failed)+1][0],slots[len(failed)+2][0],'closed')
    assert [r.action for r in actions] == ['fired','ack','note','close','recovered']
    assert outbox == [('fired','accepted',1),('recovered','accepted',1)]
    assert len(messages)==2
    for message,label in zip(messages,['故障','恢复']):
        assert label in message['Subject'] and '#1' in message.get_content()
        print(message['Subject'],flush=True)
    expected = []
    for row in slots:
        attempts = json.loads(row.attempts)
        code = 503 if row.decision=='fail' else 200
        assert len(attempts)==(2 if code==503 else 1)
        assert attempts[-1]['request_id']==row.final_request_id
        for a in attempts:
            assert a['status']==code
            expected.append(f"{code} {'-' if code==503 else '200'} {a['request_id']}")
        print(row.scheduled_at, row.decision, [a['ms'] for a in attempts])
    assert path.read_text().splitlines()[3:] == expected
    assert len(set(line.split()[-1] for line in expected))==len(expected)
