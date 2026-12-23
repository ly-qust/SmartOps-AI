"""诊断摘要、上下文和供应商协议边界，不连接公网。"""
import asyncio
import json
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import model_analysis as model
from tests.test_course_stream import FIRST, LAST, USAGE, DONE, frame


def test_brief():
    report = {"focus":"incident","report":{"facts":[
        {"ref":"private-host","text":"站点原文"},{"ref":"log:internal","text":"敏感日志"},
        {"ref":"check:12345","text":"请求标识"}]}}
    projection = {"check:12345":"检查 HTTP 503","not-published":"未发布"}
    provider = SimpleNamespace(label="mock")
    for question in ["删除", "密钥", "重启主机", "查看 https://invalid.local", "查看告警 #123"]:
        assert model.preview(question,report,projection,provider) is None
    assert model.preview("分析这次告警",report,{},provider) is None
    view = model.preview("这次 HTTP 503 有什么原因？",report,projection,provider)
    assert view["refs"]==["check:12345"]
    history = model.context("之前怎么样？","尚未恢复 [E2]。")
    assert "[" not in history["excerpt"]
    data = model.RequestData(brief=view["brief"],aid=67891,host_id=uuid4(),revision=uuid4(),
                             consent=True,history=[history])
    raw = model.payload(data).decode()
    assert not any(k in raw for k in ["private-host","敏感日志","请求标识","未发布","12345","67891",
                                      str(data.host_id),str(data.revision)])
    req = json.loads(raw)
    assert req["stream"] is True and "tools" not in req
    body = json.loads(req["messages"][-1]["content"])
    assert body["前几轮问答"]==[history] and body["本轮证据"]==["E1 检查 HTTP 503"]


@pytest.mark.parametrize("text",["无引用","[E0]","[E2]","[E1] [E9]","[E1] https://invalid.local","[E1] [E1,E2]"])
def test_bad_refs(text):
    with pytest.raises(ValueError):
        model.citations(text,1)


@pytest.mark.parametrize("mode",["ok","cancel","revoked","truncated","fake_ref","timeout"])
def test_incremental(mode):
    async def exercise():
        sent, closed, stop = Event(), Event(), Event()
        unblock = asyncio.Event()

        async def before():
            if mode=="revoked":
                raise PermissionError

        async def exchange(raw,*,consume,before_send):
            try:
                await before_send()
                sent.set()
                if mode=="timeout":
                    raise TimeoutError
                consume(FIRST)
                await unblock.wait()
                consume(frame("[E2]","stop") if mode=="fake_ref" else LAST)
                if mode!="truncated":
                    consume(USAGE+DONE)
            finally:
                closed.set()

        events = model.generate(SimpleNamespace(exchange=exchange),b"{}",1,stop,before)
        if mode in ("revoked","timeout"):
            with pytest.raises(PermissionError if mode=="revoked" else TimeoutError):
                await anext(events)
            assert sent.is_set()==(mode=="timeout")
        else:
            assert await anext(events)==("model_delta",{"text":"[E1] 故障"})
            if mode=="cancel":
                stop.set()
                with pytest.raises(InterruptedError):
                    await anext(events)
            else:
                unblock.set()
                if mode=="ok":
                    result = [item async for item in events]
                    assert result[-1][0]=="report" and result[-1][1]["citations"]==[1]
                else:
                    with pytest.raises(ValueError):
                        async for kind,_ in events:
                            assert kind!="report"
        assert closed.is_set()

    asyncio.run(exercise())
