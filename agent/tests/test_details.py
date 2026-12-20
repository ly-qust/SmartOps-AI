"""扩展读数只验证口径，合成数据不会上报。"""
import json
import secrets
import sys
from types import SimpleNamespace

import httpx
import pytest

from smartops_agent import details
from smartops_agent.sampler import read, cpu_delta


def test_devices(monkeypatch):
    ticks = iter([1,3,5,7])
    monkeypatch.setattr(details, "time", SimpleNamespace(monotonic=lambda:next(ticks)))
    monkeypatch.setattr(details.psutil, "net_connections", lambda **kw: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(details.psutil, "cpu_times", lambda **kw: [(1,0,0,2,0,0,0,0)])
    def counters(n):
        return {"sda":SimpleNamespace(read_bytes=n*512,read_count=n,read_time=n*3,
                                      write_bytes=0,write_count=0,write_time=0)}
    values = iter([counters(1),counters(5),counters(0),{}])
    monkeypatch.setattr(details.psutil, "disk_io_counters",lambda **kw:next(values))
    collector = details.Details()
    first = collector.collect(read,cpu_delta)
    assert first["connections"] is None and first["quality"]["connections"] == "denied"
    assert first["blocks"]["sda"]["read_bytes"] is None and first["cores"] == [None]
    second = collector.collect(read,cpu_delta)["blocks"]["sda"]
    assert second == dict(read_bytes=1024,read_count=2,read_ms=3,write_bytes=0,write_count=0,write_ms=None)
    assert collector.collect(read,cpu_delta)["blocks"]["sda"]["read_bytes"] is None
    assert collector.collect(read,cpu_delta)["blocks"] == {}


@pytest.mark.skipif(sys.platform!="linux", reason="Linux state lock")
def test_rotation_preserves_identity_and_seq(tmp_path,monkeypatch):
    from smartops_agent import transport
    url = "https://localhost"
    path = tmp_path/"identity.json"
    tmp_path.chmod(0o700)
    old, new, ticket = [secrets.token_urlsafe(32) for _ in range(3)]
    identity = dict(url=url,interval_s=15,seq=49,token=old)
    transport.save(path,identity)
    def handle(request):
        assert request.url.path == "/api/v1/agent/rotate"
        assert request.headers["authorization"] == "Bearer "+old
        assert json.loads(request.content) == {"ticket":ticket}
        return httpx.Response(200,json={"token":new})
    monkeypatch.setattr(transport,"client",lambda *args:httpx.Client(
        transport=httpx.MockTransport(handle),base_url=url+"/api/v1/"))
    def start(self,duration):
        assert self.headers["Authorization"] == "Bearer "+new
        return 0
    monkeypatch.setattr(transport.Reporter,"run",start)
    assert transport.launch(tmp_path,url,None,None,15,ticket) == 0
    assert json.loads(path.read_text()) == dict(identity,token=new)
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("tty", [True,False])
def test_ticket_input(monkeypatch,tty,capsys,caplog):
    from smartops_agent import __main__ as cli, transport
    # CLI 会设置进程日志等级。由夹具恢复，不能影响后续队列日志断言。
    caplog.set_level("INFO", logger="smartops.agent")
    secret = secrets.token_urlsafe(32)
    monkeypatch.setattr(sys,"platform","linux")
    monkeypatch.setattr(sys,"argv",["agent","--run","--state-dir","unused","--ca","unused",
                                    "--url","https://localhost","--rotate-stdin"])
    monkeypatch.setattr(sys,"stdin",SimpleNamespace(isatty=lambda:tty,
        readline=lambda:pytest.fail("unexpected terminal echo") if tty else secret+"\n"))
    monkeypatch.setattr(cli.getpass,"getpass",lambda prompt:secret if tty else pytest.fail("pipe"))
    monkeypatch.setattr(transport,"launch",lambda *args:0 if args[-1]==secret and args[3] is None else 1)
    assert cli.main() == 0
    output = capsys.readouterr()
    assert secret not in output.out+output.err
