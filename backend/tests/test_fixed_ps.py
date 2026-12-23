"""隔离 MySQL 上验证固定任务。WSL 实测仅由显式实验入口选择。"""
import asyncio
import json
import subprocess
import sys
from datetime import timedelta
from unittest.mock import patch
from pathlib import Path

import httpx
from sqlalchemy import text

from app import runtime_reads as runtime
from app.main import app
from app.security import stamp, utc
from tests.test_revocation import admin_session
from tests.test_snapshot_concurrency import binding
from tests.test_monitor import fixture_sample
from tests.test_monitor import sign_in
from app.security import issue, new_id


def test_fixed_ps(isolated_mysql, admin_session, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "CONFIG", tmp_path/"runtime.json")
    asyncio.run(exercise(isolated_mysql, admin_session))


def linux(params, kind=runtime.PS, *, distro='Ubuntu'):
    if distro not in ("Ubuntu","Ubantu2") or kind not in runtime.COMMANDS or params != {"operation":kind}:
        raise ValueError("unexpected operation")
    # 仅转交无身份、无令牌的已校验枚举。WSL 只返回数字投影。
    code = ("import json,sys; from agent.smartops_agent.fixed_ps import collect; "
            "p=json.load(sys.stdin); print(json.dumps(collect(p,p['operation'])))")
    result = subprocess.run(["wsl.exe","-d",distro,"--exec","python3","-E","-s","-B","-c",code],
                            cwd=Path(__file__).resolve().parents[2],input=json.dumps(params),
                            text=True,capture_output=True,timeout=25,check=True)
    return json.loads(result.stdout)


async def exercise(engine, admin, *, live=False, question="列出所有进程"):
    uid,cookies,headers = admin
    with engine.begin() as db:
        aid,hid,credentials = binding(db)
        _,_,other = binding(db)
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    opts = dict(transport=httpx.ASGITransport(app=app,client=("127.0.0.83",1234)),
                base_url="https://localhost/api/v1/")
    async with (httpx.AsyncClient(**opts,cookies=cookies,headers=headers) as api,
                httpx.AsyncClient(**opts,headers=credentials) as reader):
        base = f"hosts/{host}/commands"
        (await reader.post("agent/snapshots",json=fixture_sample())).raise_for_status()
        points = (await api.get(f"hosts/{host}/metrics")).raise_for_status().json()["items"]
        assert len(points) == 1
        ask = dict(question=question)
        claim = "agent/read-requests/claim"
        kind = dict(type=runtime.PS)
        assert (await api.post(base,json=ask)).status_code == 403
        registration = json.dumps(dict(ps_readers=[dict(host_id=host,agent_id=agent,readers=[uid])]))
        runtime.CONFIG.write_text(registration)
        if not live:
            for phrase in ("查看磁盘使用情况","查看内存","查看网络监听端口","查看系统运行时间"):
                assert (await api.post(base,json=dict(question=phrase))).status_code == 403
            assert (await api.post("assistant/local-speech",json={"pcm":"A"*6400})).status_code == 403
            for role in ("operator","viewer"):
                account = dict(login=new_id(),password=issue())
                member = (await api.post("users",json=dict(account,role=role))).raise_for_status().json()["id"]
                runtime.CONFIG.write_text(json.dumps(dict(ps_readers=[
                    dict(host_id=host,agent_id=agent,readers=[uid,member])])))
                async with httpx.AsyncClient(**opts,headers={"Origin":"https://127.0.0.1:15173"}) as guest:
                    await sign_in(guest,account)
                    assert (await guest.post(base,json=ask)).status_code == 403
                    if role == "viewer":
                        (await api.put(f"users/{member}/grants/{host}",json={"enabled":True})).raise_for_status()
                        assert (await guest.post(base,json=ask)).status_code == 403
            runtime.CONFIG.write_text(registration)
            assert (await api.post(base,json=dict(ask,model=True))).status_code == 403
            class Revoke:
                target = (uid,host)
                def select(self):
                    runtime.CONFIG.write_text("{}")
                    return "list_processes"
            with patch.object(app.state,"ps_selector",Revoke(),create=True):
                assert (await api.post(base,json=dict(ask,model=True))).status_code == 403
            runtime.CONFIG.write_text(registration)
            assert (await reader.post(claim,json=kind)).status_code == 204
        for invalid in ("列出所有进程 | cat", "ps -ef", "重启服务", "列出所有进程;who"):
            assert (await api.post(base,json=dict(question=invalid))).status_code == 403
        assert (await api.post(base,json=dict(ask,argv=[]))).status_code == 422
        if not live:
            with engine.begin() as holder:
                holder.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"),dict(id=uid))
                assert (await api.post(base,json=ask)).status_code==429
        rid = (await api.post(base,json=ask)).raise_for_status().json()["read_id"]
        assert (await api.post(base,json=ask)).json()["read_id"] == rid
        assert (await reader.post(claim,json=kind,headers=other)).status_code == 204
        if live:
            # 同一台实验机，HTTP 由进程内 ASGI 转接，实际走 Agent 的领取、范围检查和租约处理。
            loop = asyncio.get_running_loop()
            class Local:
                def post(self, path, **kw):
                    return asyncio.run_coroutine_threadsafe(reader.post(path,**kw),loop).result(timeout=8)
            with patch("sys.path", [str(Path(__file__).resolve().parents[2]/"agent"), *sys.path]):
                from smartops_agent import runtime_reader
            identity = {"token":credentials["Authorization"].split()[1]}
            with patch.object(runtime_reader.fixed_ps,"collect",linux):
                accepted = await asyncio.to_thread(runtime_reader.poll,Local(),identity,runtime.PS,[runtime.PS])
                assert accepted
        else:
            job = (await reader.post(claim,json=kind)).raise_for_status().json()
            assert job["params"] == {"operation":runtime.PS} and job["read_id"] == rid
            assert (await reader.post(claim,json=kind)).status_code == 204
            now = stamp(utc())
            result = dict(started=now,ended=now,status="ok",exit_code=0,items=[dict(pid=53,ppid=1)],
                          truncated=False,lease_id=job["lease_id"],observed_at=stamp(utc()))
            endpoint = f"agent/read-requests/{rid}/ps-result"
            assert (await reader.post(endpoint,json=dict(result,cmd="bad"))).status_code == 422
            old = stamp(utc()-timedelta(seconds=30))
            assert (await reader.post(endpoint,json=dict(result,started=old,ended=old,observed_at=old))).status_code == 422
            assert (await reader.post(endpoint,json=result)).status_code == 204
        page = (await api.get(base+"/"+rid)).raise_for_status().json()
        assert page["status"] == "ok" and page["exit_code"] == 0 and page["items"]
        assert page["host_id"] == host and page["command"] == "/usr/bin/ps -ef"
        assert all(set(row)=={"pid","ppid"} for row in page["items"])
        runtime.CONFIG.write_text("{}")
        assert (await api.get(base+"/"+rid)).status_code == 403
        if not live:
            source = dict(host_id=host,agent_id=agent,readers=[uid])
            operation = "commands.free.v1"
            runtime.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
                dict(source,operation=operation)])))
            for phrase in ("还有多少可用内存？| cat","还有多少可用内存;who","查看内存;who","查看内存 >file","查看内存 | cat","查看磁盘使用情况"):
                assert (await api.post(base,json=dict(question=phrase))).status_code == 403
            request = dict(question="还有多少可用内存？")
            assert (await api.post(base,json=dict(request,model=True))).status_code == 403
            rid2 = (await api.post(base,json=request)).raise_for_status().json()["read_id"]
            assert (await api.post(base,json=ask)).status_code == 429
            assert (await reader.post(claim,json=kind)).status_code == 204
            job = (await reader.post(claim,json=dict(type=operation))).raise_for_status().json()
            assert job["params"] == {"operation":operation} and job["read_id"] == rid2
            endpoint = f"agent/read-requests/{rid2}/system-result"
            now = stamp(utc())
            data = dict(started=now,ended=now,status="ok",exit_code=0,items=[],operation="commands.ss.v1",
                        truncated=False,lease_id=job["lease_id"],observed_at=now)
            assert (await reader.post(endpoint,json=data)).status_code == 404
            data.update(operation=operation,items=[dict(total="8Gi",used="3Gi",available="4Gi")])
            runtime.CONFIG.write_text(registration)
            assert (await reader.post(endpoint,json=data)).status_code == 403
            assert (await api.get(base+"/"+rid2)).status_code == 403
            # 排队时取消后不可领取。已领取时与提交竞争，只允许一个终态。
            for running in (False,True):
                key = (await api.post(base,json=ask)).raise_for_status().json()["read_id"]
                if running:
                    claimed = (await reader.post(claim,json=kind)).raise_for_status().json()
                path = base+"/"+key+"/cancel"
                assert (await api.post(path,json={})).json()["state"]=="cancelled"
                assert (await api.post(path,json={})).json()["state"]=="cancelled"
                assert (await reader.post(claim,json=kind)).status_code==204
                if running:
                    late = dict(result,lease_id=claimed["lease_id"])
                    assert (await reader.post(f"agent/read-requests/{key}/ps-result",json=late)).status_code==409
            assert (await api.post(base+"/"+rid+"/cancel",json={})).json()["state"]=="succeeded"
            key = (await api.post(base,json=ask)).raise_for_status().json()["read_id"]
            claimed = (await reader.post(claim,json=kind)).raise_for_status().json()
            now = stamp(utc())
            payload = dict(result,lease_id=claimed["lease_id"],started=now,ended=now,observed_at=now)
            cancelled, submitted = await asyncio.gather(api.post(base+"/"+key+"/cancel",json={}),
                reader.post(f"agent/read-requests/{key}/ps-result",json=payload))
            assert (cancelled.json()["state"],submitted.status_code) in {("cancelled",409),("succeeded",204)}
        return page


def test_operation_projection():
    import pytest
    from app.runtime_contracts import SystemResult
    now = stamp(utc())
    payload = dict(operation="commands.ss.v1",items=[dict(protocol="tcp",port=22)],
                   lease_id=new_id(),started=now,ended=now,observed_at=now,status="ok",exit_code=0,truncated=False)
    SystemResult.model_validate(payload)
    for change in (dict(operation="commands.df.v1"),dict(operation=runtime.PS),
                   dict(items=[dict(protocol="tcp",port=22,address="private")]),dict(exit_code=1)):
        with pytest.raises(ValueError):
            SystemResult.model_validate(dict(payload,**change))


def test_local_audio_bounds(monkeypatch):
    import pytest
    from fastapi import HTTPException, Request
    from app import local_speech as voice
    request = Request(dict(type="http",method="POST",scheme="https",path="/",query_string=b"",
                           headers=[(b"host",b"127.0.0.1"),(b"origin",b"https://127.0.0.1")],
                           client=("127.0.0.1",123),app=app))
    monkeypatch.setattr(voice,"enabled",lambda req:True)
    monkeypatch.setattr(voice,"_next",0)
    monkeypatch.setattr(voice,"recognize",lambda data:"weak")
    for bad in ("!"*6400,"A"*6404,"A"*213336):
        with pytest.raises(HTTPException) as error:
            voice.transcribe(request,voice.Audio(pcm=bad))
        assert error.value.status_code==422
    audio = voice.Audio(pcm="A"*6400)
    assert voice.transcribe(request,audio)=={"text":None,"reason":"weak"}
    monkeypatch.setattr(voice,"_next",0)
    monkeypatch.setattr(voice,"recognize",lambda data:"no_match")
    assert voice.transcribe(request,audio)=={"text":None,"reason":"no_match"}
    with pytest.raises(HTTPException) as error:
        voice.transcribe(request,audio)
    assert error.value.status_code==429


def test_dictation_draft_and_restricted_scopes(monkeypatch):
    import base64
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException
    from app import local_speech, runtime_reads

    phrase="今天下午帮我看看服务器的情况"
    encoded=base64.b64encode(phrase.encode())
    monkeypatch.setattr(local_speech,"_run",lambda raw,mode:b"review:"+encoded)
    assert local_speech.dictate(b"")==dict(text=phrase,review=True)
    for invalid in (b"0",b"text:****",b"text:"+base64.b64encode(b"a"*161)):
        monkeypatch.setattr(local_speech,"_run",lambda raw,mode:invalid)
        with pytest.raises(HTTPException) as err:
            local_speech.dictate(b"")
        assert err.value.status_code==503
    for state in (SimpleNamespace(course=object()), SimpleNamespace(command_model=SimpleNamespace(scope=object()))):
        request=SimpleNamespace(app=SimpleNamespace(state=state))
        with pytest.raises(HTTPException) as err:
            runtime_reads.local_voice(request,local_speech.Audio(pcm="A"*6400,dictation=True),None)
        assert err.value.status_code==403


def test_sensevoice_limits(monkeypatch):
    import base64
    import pytest
    from fastapi import HTTPException, Request
    from app import local_speech as voice
    request = Request(dict(type="http",method="POST",scheme="https",path="/",query_string=b"",
        headers=[(b"host",b"127.0.0.1"),(b"origin",b"https://127.0.0.1")],
        client=("127.0.0.1",123),app=app))
    monkeypatch.setattr(voice,"enabled",lambda req:True)
    monkeypatch.setattr(voice,"_next",0)
    monkeypatch.setattr(voice.sensevoice_worker,"installed",lambda:True)
    monkeypatch.setattr(voice,"neural_dictate",len)
    pcm=base64.b64encode(bytes(384000)).decode()
    for free,neural,status in [(False,True,403),(True,False,422),(False,False,422)]:
        with pytest.raises(HTTPException) as exc:
            voice.transcribe(request,voice.Audio(pcm=pcm,dictation=free,sensevoice=neural))
        assert exc.value.status_code==status
    data=voice.Audio(pcm=pcm,dictation=True,sensevoice=True)
    assert voice.transcribe(request,data)==384000
    with pytest.raises(HTTPException) as busy:
        voice.transcribe(request,data)
    assert busy.value.status_code==429
