"""兼容 Chat Completions 的工具选择。当前仅可达显式登记的本机 HTTPS 协议夹具。

部署侧提供目的地与密钥。只发送本次确认的文字及无参数工具表，不发主机、日志、
采样和历史。响应只选工具名，实际参数始终由后端从当前已授权告警绑定。
"""
import http.client
import ipaddress
import json
import re
import ssl
import time
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from . import database
from .contracts import Contract
from .diagnosis import TOOLS, _unique

DESCRIPTIONS = {
    "get_alerts": "核对当前网站事件及恢复状态",
    "get_service_checks": "查看触发检查和最终响应",
    "get_metrics_history": "核对同一时间窗的 CPU 和内存",
    "get_logs": "申请本地日志核对，必须同时选择 get_service_checks，不返回日志给模型",
}


class Profile(Contract):
    provider: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,48}$")
    base_url: str = Field(max_length=320)
    model_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")

    @field_validator("base_url")
    @classmethod
    def canonical(cls, value):
        if not re.fullmatch(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?(?:/[a-zA-Z0-9_-]+)*", value):
            raise ValueError("invalid_endpoint")
        url = urlsplit(value)
        if not url.hostname or not (url.port or 443) <= 65535:
            raise ValueError("invalid_endpoint")
        return value

    def local(self):
        return urlsplit(self.base_url).hostname == "127.0.0.1"


def profile():
    path = database.DB_DIR / "ai-provider.json"
    try:
        if path.stat().st_size <= 4096:
            return Profile.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        pass
    return None


def key_path():
    return database.DB_DIR / "ai-model.key"


class InvalidProposal(ValueError):
    """收到不可采信的工具提议时整批停止，不能扩大为默认工具集合。"""


def body(config, question, available):
    tools = [dict(type="function", function=dict(name=name, description=DESCRIPTIONS[name],
                  parameters=dict(type="object", properties={}, additionalProperties=False)))
             for name in TOOLS if name in available]
    if config.provider=="qwen-loopback":
        return json.dumps(dict(model=config.model_id,messages=[dict(role="user",content=question)],
            tools=tools,tool_choice="auto",parallel_tool_calls=True,enable_thinking=False,
            stream=False,max_tokens=384),ensure_ascii=False).encode()
    return json.dumps(dict(model=config.model_id, messages=[dict(role="user", content=question)],
                           tools=tools, tool_choice="required", stream=False, max_tokens=384)).encode()


def parse(raw):
    return parse_allowed(raw, TOOLS)


def parse_allowed(raw, allowed):
    """拒绝重复键、非空参数、额外动作和未知工具。整批验证成功后才可执行。"""
    try:
        reply = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        choice, = reply["choices"]
        message = choice["message"]
        calls = message["tool_calls"]
        if (message.get("function_call") is not None or choice.get("finish_reason") != "tool_calls" or message.get("role") != "assistant"
                or message.get("content") not in (None, "") or not isinstance(calls, list)
                or not 1 <= len(calls) <= len(allowed)):
            raise ValueError
        selected = set()
        for call in calls:
            fn = call["function"]
            name = fn["name"]
            if (call.get("type") != "function" or set(call) - {"id", "type", "function"}
                    or set(fn) != {"name", "arguments"} or name not in allowed or name in selected
                    or not isinstance(fn["arguments"], str)
                    or json.loads(fn["arguments"], object_pairs_hook=_unique) != {}):
                raise ValueError
            selected.add(name)
        if "get_logs" in selected and "get_service_checks" not in selected:
            raise ValueError
        return selected
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise InvalidProposal("invalid_tool_call") from None


def parse_qwen(raw, model_id):
    """复用千问专属索引检查，不启用外部地址，不接受工具以外的生成内容。"""
    from .qwen_contract import _proposal
    try:
        data = json.loads(raw.decode("utf-8"),object_pairs_hook=_unique)
        if data["model"] != model_id or not isinstance(data["choices"],list):
            raise ValueError
        choice, = data["choices"]
        names, diagnostic = _proposal(choice)
        if diagnostic not in ("tools_plain","tools_indexed"):
            raise ValueError
        return set(names)
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
        raise InvalidProposal("invalid_tool_call") from None


def select(config, question, timeout, available=frozenset(TOOLS)):
    """只连回环数字地址，强制项目 CA 和主机名校验。不跟随重定向或环境代理。"""
    if not config.local() or timeout <= 0:
        raise ValueError("blocked")
    url = urlsplit(config.base_url)
    address = str(ipaddress.IPv4Address(url.hostname))
    if key_path().stat().st_size > 1024:
        raise ValueError("invalid_key")
    key = key_path().read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[!-~]{1,1024}", key):
        raise ValueError("invalid_key")
    deadline = time.monotonic() + timeout
    context = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
    conn = http.client.HTTPSConnection(address, url.port or 443, timeout=timeout, context=context)
    try:
        conn.connect()
        if conn.sock.getpeername()[0] != address:
            raise ValueError("blocked")
        conn.request("POST", url.path+"/chat/completions", body(config, question, available),
                     {"Authorization":"Bearer "+key, "Content-Type":"application/json",
                      "Accept-Encoding":"identity", "Connection":"close"})
        response = conn.getresponse()
        if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                or response.headers.get_content_type() != "application/json"):
            raise ValueError("invalid_response")
        raw = bytearray()
        while len(raw) <= 32768:
            if time.monotonic() >= deadline:
                raise TimeoutError
            chunk = response.read1(32769-len(raw))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) > 32768 or time.monotonic() >= deadline:
            raise ValueError("response_limit")
        selected = parse_qwen(raw,config.model_id) if config.provider=="qwen-loopback" else parse(raw)
        if not selected.issubset(available):
            raise InvalidProposal("restricted_tool")
        return selected
    finally:
        conn.close()
