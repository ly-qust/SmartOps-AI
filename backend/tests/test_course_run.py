"""只使用临时账本、内存连接与固定响应，不触达网络。"""
import asyncio
from contextlib import asynccontextmanager, closing
import json
from types import SimpleNamespace

import pytest

from app import course_run as run, qwen_trial as t
from app.course_tools import COMMANDS
from tests.course_session import Session
from tests.test_course_stream import FIRST,LAST,USAGE,DONE
from tests.test_qwen_trial import seed_failure, response


@pytest.fixture
def batch(tmp_path,monkeypatch):
    path = tmp_path/"trial"
    monkeypatch.setattr(t,"ROOT",path)
    seed_failure(path)
    sent = []

    @asynccontextmanager
    async def connect():
        yield None,None

    async def fourth(*args,**kwargs):
        reply = response(t.PS_TOOL)
        reply["usage"] = dict(prompt_tokens=540,completion_tokens=17,total_tokens=557)
        reply["choices"][0]["message"]["tool_calls"][0]["index"]=0
        return json.dumps(reply).encode()

    monkeypatch.setattr(run.net,"connect",connect)
    monkeypatch.setattr(run.net,"exchange",fourth)
    with closing(t.ledger(path,existing=True)) as db:
        t.reserve(db,2,review=True)
        t.settle(db,2,run.c.Result(509,14,(t.A,),"match","tools_indexed"),447)
        t.reserve(db,3,batch=True)
        t.settle(db,3,run.c.Result(569,29,(t.A,t.M),"mismatch","tools_indexed"),706)
        def fixed(db,seq,result,ms):
            original(db,seq,result,469)
        original = t.settle
        with monkeypatch.context() as patch:
            patch.setattr(t,"settle",fixed)
            asyncio.run(t.web_ps(db,"fixture"))
        run.preflight()
        yield db,sent


def test_all_slots(batch,monkeypatch):
    db,sent = batch
    prefix = t.rows(db)
    history = []
    output = []
    class Writer:
        def write(self,raw):
            sent.append(raw)
        async def drain(self):
            pass

    @asynccontextmanager
    async def connect():
        n = len(history)+1
        reader = asyncio.StreamReader()
        if n==7:
            media,body = b"text/event-stream",FIRST+LAST+USAGE+DONE
        else:
            names = run.c.CASES[15][1] if n==6 else (COMMANDS[Session.operation(n)][0],)
            reply = response(names[0])
            reply["choices"][0]["message"]["tool_calls"] = [
                dict(response(name)["choices"][0]["message"]["tool_calls"][0],index=i)
                for i,name in enumerate(names)]
            media,body = b"application/json",json.dumps(reply).encode()
        reader.feed_data(b"HTTP/1.1 200 OK\r\nContent-Type: "+media+b"\r\nContent-Length: "+
                         str(len(body)).encode()+b"\r\n\r\n"+body)
        reader.feed_eof()
        yield reader,Writer()

    monkeypatch.setattr(run.net,"connect",connect)
    for n in range(1,9):
        asyncio.run(run.request(db,history,n,"fixture",output.append))
        assert sent[-2]==run.plan(n)
        with pytest.raises(run.Blocked):
            run.preflight()
    assert len(sent)==24 and len(output)==2
    assert t.rows(db)[:4]==prefix and len(t.rows(db))==12
    with pytest.raises(run.Blocked):
        asyncio.run(run.request(db,history,9,"fixture",output.append))
    with pytest.raises(run.Blocked):
        t.reserve(db,13,batch=True)


@pytest.mark.parametrize("fault",["timeout","bad","budget","changed","race"])
def test_stops(batch,monkeypatch,fault):
    db,sent = batch
    async def post(*args,**kwargs):
        sent.append(1)
        if fault=="timeout":
            raise TimeoutError
        return json.dumps(response("unknown")).encode()

    monkeypatch.setattr(run.net,"_post",post)
    if fault=="budget":
        monkeypatch.setattr(run.c,"RESERVE",run.c.RESERVE+1)
    if fault=="changed":
        monkeypatch.setattr(run,"DIGEST","changed")
    if fault=="race":
        @asynccontextmanager
        async def race():
            with closing(t.ledger(t.ROOT,existing=True)) as other, other:
                other.execute("CREATE TABLE course_batch(seq INTEGER PRIMARY KEY,body TEXT)")
            yield None,None
        monkeypatch.setattr(run.net,"connect",race)
    with pytest.raises((run.Blocked,TimeoutError)):
        asyncio.run(run.request(db,[],1,"fixture",None))
    with pytest.raises(run.Blocked):
        run.preflight()
    if fault in ("timeout","bad"):
        assert sent==[1]
        assert t.rows(db)[-1][1]==("pending" if fault=="timeout" else "invalid")
    else:
        assert sent==[]


def test_voice_gate():
    user = SimpleNamespace(id=1,sid="session")
    other = SimpleNamespace(id=1,sid="other")
    session = Session(1,"host",None)
    session.bind(user)
    assert session.begin_voice(user) is None
    session.finished,session.armed = 7,8
    def confirm():
        return session.command(user,"host","commands.ps.v1","列出所有进程")
    assert not confirm()
    session.voice(other,session.begin_voice(other))
    assert not confirm()
    expired = session.begin_voice(user)
    current = session.begin_voice(user)
    session.voice(user,expired)
    assert not confirm()
    session.voice(user,current)
    assert not session.command(user,"host","commands.ps.v1","列出所有进程 | cat")
    assert confirm() and not confirm()


def test_local_preflight_only(batch,monkeypatch,capsys):
    import sys
    db,sent = batch
    path = t.ROOT/"attempts.sqlite3"
    before = path.read_bytes()
    monkeypatch.setattr(t,"read_key",lambda:pytest.fail("unexpected key"))
    monkeypatch.setattr(run.net,"connect",lambda:pytest.fail("unexpected network"))
    monkeypatch.setattr(sys,"argv",["trial","LedgerCheck"])
    assert t.main()==0
    assert "Essentials 暂停" in capsys.readouterr().out
    assert path.read_bytes()==before and not sent
    monkeypatch.setattr(t,"ROOT",path.parent/"missing")
    assert t.main()==2
    assert not t.ROOT.exists()


def test_preflight_access_denied(monkeypatch,tmp_path):
    monkeypatch.setattr(t,"ROOT",tmp_path)
    def denied(*args,**kwargs):
        raise PermissionError()
    monkeypatch.setattr(t,"ledger",denied)
    with pytest.raises(run.Blocked,match="attempts.sqlite3"):
        run.preflight()
    with monkeypatch.context() as patch:
        patch.setattr(run.os,"scandir",denied)
        with pytest.raises(run.Blocked,match="qwen-m42"):
            run.preflight()
