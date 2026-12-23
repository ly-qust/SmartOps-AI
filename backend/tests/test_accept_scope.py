"""授权边界单测，不启用网络、密钥或数据库。"""
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from app.command_model import Question
from app.model_analysis import RequestData


@pytest.mark.skipif(sys.platform!="win32", reason="Windows 验收入口")
def test_accept_scope(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from deploy.accept import Scope, QUESTIONS, FIRST, NEXT
    guard = Scope(9,11)
    for n,question in enumerate(QUESTIONS):
        q = Question(question=question,consent=True)
        assert guard.allows(n,1,9,"command",q)
        assert not guard.allows(n+1,1,9,"command",q)
        assert not guard.allows(n,1,10,"command",q)
    voice = Question(voice_intent="commands.ps.v1",consent=True)
    assert not guard.allows(4,1,9,"command",voice)
    guard.voice(1)
    assert guard.allows(4,1,9,"command",voice)
    assert not guard.allows(4,2,9,"command",voice)
    assert not guard.allows(4,1,9,"command",Question(question=voice.message(),consent=True))
    guard.record = (1,guard.record[1]-121)
    assert not guard.allows(4,1,9,"command",voice)
    brief = dict(question=FIRST,topic="告警排查",
                 evidence=["E1 网站告警尚未确认恢复","E2 触发检查：HTTP 503，尝试 1 次"])
    def valid(n=5,aid=11,history=(),**change):
        data = RequestData(aid=aid,host_id=uuid4(),revision=uuid4(),consent=True,
                           brief={**brief,**change},history=list(history))
        return guard.allows(n,1,9,"analysis",data)
    past = [dict(question=FIRST,excerpt="未确定原因")]
    assert valid() and valid(6,question=NEXT,history=past)
    assert not valid(history=past) and not valid(6,question=NEXT)
    assert not valid(aid=12) and not valid(question="其他问题")
    assert not valid(evidence=brief["evidence"]+["E3 指标"])
    assert not valid(7,question=NEXT,history=past)
