"""独立 HTTPS 浏览器演练。主机指标来自隔离样本，网站及邮件走回环网络。"""
import asyncio
import socketserver
from http.server import ThreadingHTTPServer

from app import egress,site_worker
from tests.isolated_web import run_web
from tests.test_sites import Website,Receiver,config,server


def seed(api,host):
    api.post("probes",json=dict(name="订单入口",endpoint="demo",route="inbox",hosts=[host],
                                  rule=dict(failures=1))).raise_for_status()
    asyncio.run(site_worker.run(once=True))


def test_browser(isolated_mysql,monkeypatch,tmp_path):
    monkeypatch.setattr(egress,"CONFIG",tmp_path/"sites.json")
    with server(ThreadingHTTPServer,Website,True) as web,server(socketserver.ThreadingTCPServer,Receiver) as mail:
        config(egress.CONFIG,web,mail)
        run_web(isolated_mysql,monkeypatch,True)
        assert len(mail.messages)==1
