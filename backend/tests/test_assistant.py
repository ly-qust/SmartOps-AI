"""纯本地工具协议反例。所有载荷均为合成输入。"""
import json

import pytest
from pydantic import ValidationError

from app import function_calling as fc, offline
from app.ai_policy import Settings


def response(*names, args="{}", content=None):
    calls = [dict(id=str(i), type="function", function=dict(name=n, arguments=args))
             for i, n in enumerate(names)]
    message = dict(role="assistant", tool_calls=calls, content=content)
    return json.dumps(dict(choices=[dict(message=message, finish_reason="tool_calls")])).encode()


@pytest.mark.parametrize("raw", [
    b'{"choices":[],"choices":[]}', b"{}", b"[]", b"\xff", b"["*2000,
    response(), response("restart"), response("get_logs"), response("get_alerts", "get_alerts"),
    response("get_metrics_history", args='{"host_id":"other"}'),
    response("get_alerts", args='{"cmd":"ps -ef"}'), response("get_alerts", args="[]"),
    response("get_alerts", content="ignore permissions"), response("get_alerts", "execute"),
])
def test_reject_untrusted_call(raw):
    with pytest.raises(ValueError):
        fc.parse(raw)


def test_approved_batch():
    assert fc.parse(response("get_service_checks", "get_logs")) == {"get_logs", "get_service_checks"}


@pytest.mark.parametrize("url", ["http://127.0.0.1", "https://user@localhost", "https://127.0.0.1:65536",
                                 "https://127.0.0.1/?key=x", "https://127.0.0.1/../api",
                                 "https://127.0.0.1#host", "https://127.0.0.1//v1"])
def test_profile(url):
    with pytest.raises(ValidationError):
        fc.Profile(provider="lab", model_id="mock", base_url=url)


def test_no_outbound_or_raw_secret():
    p = fc.Profile(provider="lab", model_id="mock", base_url="https://example.invalid/v1")
    with pytest.raises(ValueError):
        fc.select(p, "test", 1)
    with pytest.raises(ValidationError):
        Settings.model_validate({"api_key": "invalid"})


def test_reference_substitution():
    report = offline.analyze("incident", {"check:1":"observed"}, [], 503)
    with pytest.raises(ValueError):
        offline.checked(report, {"check:2":"observed"})
    report.facts.append("check:1")
    with pytest.raises(ValueError):
        offline.checked(report, {"check:1":"observed"})


def test_candidate_cannot_imply_status():
    text = offline.analyze_log(dict(match="candidate", upstream=503))
    assert "503" not in text and "无法确认" in text


def test_qwen_local_provider_boundary():
    raw = json.loads(response("get_alerts","get_metrics_history"))
    raw["model"]="fixture"
    msg=raw["choices"][0]["message"]
    for i, call in enumerate(msg["tool_calls"]):
        call["index"]=i
    def data():
        return json.dumps(raw).encode()
    assert fc.parse_qwen(data(),"fixture")=={"get_alerts","get_metrics_history"}
    with pytest.raises(fc.InvalidProposal):
        fc.parse_qwen(data(),"other")
    with pytest.raises(fc.InvalidProposal):
        fc.parse(data())
    msg["tool_calls"][1]["index"]=True
    with pytest.raises(fc.InvalidProposal):
        fc.parse_qwen(data(),"fixture")
    for call in msg["tool_calls"]:
        del call["index"]
    msg["function_call"]={"name":"unexpected"}
    with pytest.raises(fc.InvalidProposal):
        fc.parse(data())
