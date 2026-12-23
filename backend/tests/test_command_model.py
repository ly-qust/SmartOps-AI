"""正式命令助手回归。替换供应商传输，不打开公网或读取密钥。"""
import asyncio
import json

import httpx
import pytest
from sqlalchemy import text

from app import command_model as model, runtime_reads as runtime
from app.main import app
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding


def response(tool="get_memory_usage",argument="{}",index=0):
    return json.dumps(dict(model=model.MODEL,usage=dict(prompt_tokens=100,completion_tokens=10,total_tokens=110),
        choices=[dict(index=index,finish_reason="tool_calls",message=dict(role="assistant",
            tool_calls=[dict(type="function",index=0,function=dict(name=tool,arguments=argument))]))])).encode()


@pytest.mark.parametrize("raw", [response("shell"),response(argument='{"x":"a"}'),response(index=False),
                                 response("list_processes"),response(argument="null")])
def test_bad_response(raw):
    with pytest.raises(ValueError):
        model.parse(raw,["commands.free.v1"])


@pytest.mark.parametrize("phrase",["重启这台机器","查询进程 | cat","帮我清空磁盘","查看机器 10.0.0.1","再查一次","密钥内容","查看进程\n删除"])
def test_reject(phrase):
    with pytest.raises(ValueError):
        model.Question(question=phrase,consent=True).message()


def test_transcript_consent():
    for extra in ({},{"transcript_consent":"true"},{"transcript_consent":True,"question":"查询内存"},
                  {"transcript_consent":True,"voice_intent":runtime.PS}):
        with pytest.raises(ValueError):
            model.Question(transcript="还有多少内存",consent=True,**extra)
    with pytest.raises(ValueError):
        model.Question(transcript="重启机器",transcript_consent=True,consent=True).message()


def test_command_scope(isolated_mysql,admin_session,monkeypatch,tmp_path):
    uid,cookies,headers = admin_session
    with isolated_mysql.begin() as db:
        aid,hid,_ = binding(db)
        login = db.scalar(text("SELECT login FROM users WHERE id=:id"),dict(id=uid))
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
        count = db.scalar(text("SELECT COUNT(*) FROM audit_events WHERE action='ai.command.reserve'"))
    path = tmp_path/"runtime.json"
    monkeypatch.setattr(runtime,"CONFIG",path)
    registration = json.dumps(dict(command_readers=[dict(host_id=host,agent_id=agent,readers=[uid],
                                                        operation="commands.free.v1")]))
    provider = model.Provider(login,count+5,100,"only-fixture")
    sent = []

    revoke = False
    async def exchange(raw,before_send):
        if revoke:
            path.write_text("{}")
        await before_send()
        request = json.loads(raw)
        assert [t["function"]["name"] for t in request["tools"]]==["get_memory_usage"]
        assert host.encode() not in raw and agent.encode() not in raw
        sent.append(request["messages"][-1]["content"])
        if len(sent)==4:
            raise TimeoutError
        return response()

    monkeypatch.setattr(model.Provider,"exchange",lambda self,raw,before_send:exchange(raw,before_send))

    async def execute():
        nonlocal revoke
        transport = httpx.ASGITransport(app=app,client=("127.0.0.84",1234))
        async with httpx.AsyncClient(transport=transport,base_url="https://localhost/api/v1/",
                                     cookies=cookies,headers=headers) as client:
            base = f"hosts/{host}/command-"
            async def ask(consent=True):
                provider.last = None
                return await client.post(base+"proposals",json=dict(consent=consent,question="内存还够用吗？"))

            async def confirm(p,yes=True):
                return await client.post(base+"confirmations",json=dict(ticket=p["ticket"],command=p["command"],confirm=yes))

            assert (await ask()).status_code==403
            monkeypatch.setitem(app.state._state,"command_model",provider)
            assert (await ask()).status_code==403
            path.write_text(registration)
            assert (await ask(False)).status_code==403
            speech=dict(transcript="内存够用吗",transcript_consent=True,consent=True)
            assert (await client.post(base+"proposals",json=speech)).status_code==403
            provider.allow_transcript=True
            provider.scope=object()
            assert (await client.post(base+"proposals",json=speech)).status_code==403
            del provider.scope
            assert (await client.post(base+"proposals",json=dict(speech,consent=False))).status_code==403
            assert not sent
            first = (await ask()).raise_for_status().json()
            assert first["command"]=="/usr/bin/free -h"
            assert (await confirm(first,False)).json()=={"discarded":True}
            assert (await confirm(first)).status_code==409
            second = (await ask()).raise_for_status().json()
            path.write_text("{}")
            assert (await confirm(second)).status_code==403
            path.write_text(registration)
            third = (await ask()).raise_for_status().json()
            assert (await confirm(third)).status_code==202
            assert (await confirm(third)).status_code==409
            assert (await ask()).status_code==503
            revoke = True
            assert (await ask()).status_code==403
            path.write_text(registration)
            restarted = model.Provider(login,count+5,100,"only-fixture")
            app.state.command_model = restarted
            assert (await ask()).json()["error"]["code"]=="model_budget"
            assert len(sent)==4
    asyncio.run(execute())


def test_expiry_and_scope(monkeypatch):
    from types import SimpleNamespace
    from concurrent.futures import ThreadPoolExecutor
    owner = SimpleNamespace(id=1,sid=2)
    other = SimpleNamespace(id=1,sid=3)
    model_cli = model.Provider("operator",8,10,"local-fixture")
    assert model_cli.limit==7
    token = model_cli.remember(owner,"h",runtime.PS,{"role":"operator"})
    assert not model_cli.consume(other,"h",token)
    assert not model_cli.consume(owner,"other",token)
    with ThreadPoolExecutor(2) as pool:
        consumed = list(pool.map(lambda _:model_cli.consume(owner,"h",token),range(2)))
    assert sum(bool(x) for x in consumed)==1
    next_ticket = model_cli.remember(owner,"h",runtime.PS,{})
    future = model.time.monotonic()+61
    monkeypatch.setattr(model.time,"monotonic",lambda:future)
    assert not model_cli.consume(owner,"h",next_ticket)


def test_voice_prompt_is_server_constant():
    from app.local_speech import PHRASES,ALIASES
    assert set(ALIASES.values())<=set(PHRASES)
    assert set(model.TOOLS)==set(runtime.COMMANDS)
    for k in model.TOOLS:
        message = model.Question(voice_intent=k,consent=True).message()
        assert message not in PHRASES and message not in ALIASES
        assert model.parse(response(model.TOOLS[k][0]),model.TOOLS)[0]==k
