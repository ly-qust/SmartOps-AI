from smartops_agent import fixed_ps, runtime_reader
import pytest


def test_projection():
    header = b"UID PID PPID C STIME TTY TIME CMD\n"
    row = b"secret 12 1 0 10:01 ? 00:00:00 /private --token=secret\n"
    assert fixed_ps.project(header + row) == ([dict(pid=12,ppid=1)],False)
    assert fixed_ps.project(header + row*2)[1]
    with pytest.raises(ValueError):
        fixed_ps.project(row)


def test_denied(monkeypatch):
    monkeypatch.setattr(fixed_ps.subprocess,"Popen",lambda *a,**kw: pytest.fail("spawn"))
    for params in ({},{"operation":"ps -ef"},{"operation":fixed_ps.KIND,"args":["-f"]}):
        assert fixed_ps.collect(params)["status"] == "restricted"
    with pytest.raises(ValueError):
        runtime_reader.poll(None,None,fixed_ps.KIND,["other"])


def test_projections_and_scope():
    project = fixed_ps.project_system
    assert project("commands.ss.v1",b"Netid State\ntcp LISTEN 0 10 127.0.0.1:443 *:*\ntcp LISTEN 0 2 [::]:443 *:*")[0] == [
        dict(protocol="tcp",port=443)]
    assert project("commands.df.v1",b"Filesystem Size\nprivate 20G 10G 10G 50% /secret\nbad") == (
        [dict(root=False,total="20G",used="10G",available="10G",percent=50)],True)
    assert project("commands.free.v1",b"Mem: 8Gi 2Gi 4Gi 1Gi 2Gi 5Gi")[0][0]["available"] == "5Gi"
    assert project("commands.uptime.v1",b" 12:00 up 1 day,  2:15, 0 users, load average: 1.0, 0.5, 0.9")[0][0]["minutes"] == 1575
    for kind in fixed_ps.COMMANDS:
        assert fixed_ps.collect(dict(operation=kind,argv=[]),kind)["status"] == "restricted"
        assert not runtime_reader.validate(kind,[kind,kind])
        if kind != fixed_ps.KIND:
            assert not runtime_reader.validate(kind,[fixed_ps.KIND])
            with pytest.raises(ValueError):
                project(kind,b"private")


@pytest.mark.parametrize("code",["runtime_denied","invalid_agent","forbidden"])
def test_revocation_response(code,monkeypatch):
    from datetime import datetime,timedelta,timezone
    from uuid import uuid4
    import httpx
    def respond(req):
        if req.url.path.endswith("/claim"):
            return httpx.Response(200,json=dict(type=fixed_ps.KIND,params={"operation":fixed_ps.KIND},
                read_id=str(uuid4()),lease_id=str(uuid4()),max_bytes=65536,
                expires_at=(datetime.now(timezone.utc)+timedelta(seconds=5)).isoformat()))
        return httpx.Response(403,json={"error":{"code":code}})
    monkeypatch.setattr(fixed_ps,"collect",lambda params: {"items":[]})
    with httpx.Client(transport=httpx.MockTransport(respond),base_url="https://localhost") as http:
        def run():
            return runtime_reader.poll(http,{"token":"fixture"},fixed_ps.KIND,[fixed_ps.KIND])
        if code=="runtime_denied":
            assert run() is False
        else:
            with pytest.raises(httpx.HTTPStatusError):
                run()


def test_uninterruptible_wait_has_bound(monkeypatch):
    import io
    waits=[]
    class Stuck:
        stdout=io.BytesIO()
        def poll(self):
            return None
        def kill(self):
            waits.append("kill")
        def wait(self,timeout):
            waits.append(timeout)
            raise fixed_ps.subprocess.TimeoutExpired("df",timeout)
    class Selector:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def register(self,*args): pass
        def select(self,timeout): return []
    monkeypatch.setattr(fixed_ps.sys,"platform","linux")
    monkeypatch.setattr(fixed_ps.os,"geteuid",lambda:1000,raising=False)
    monkeypatch.setattr(fixed_ps.selectors,"DefaultSelector",Selector)
    monkeypatch.setattr(fixed_ps.subprocess,"Popen",lambda *a,**kw:Stuck())
    kind="commands.df.v1"
    assert fixed_ps.collect(dict(operation=kind),kind)["status"]=="timeout"
    assert waits==["kill",.25]
