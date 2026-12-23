"""课程扩展的封闭合成请求与工具映射。无网络、密钥或账本入口，不改变已验收的实验报文。"""
import json

from .function_calling import InvalidProposal, parse_allowed
from .qwen_contract import PS_TOOL, payload

# 只接受内部操作枚举，不接受浏览器原文、主机标识或命令参数。
COMMANDS = {
    "commands.ps.v1": (PS_TOOL, "列出所有进程。"),
    "commands.df.v1": ("get_disk_usage", "查看磁盘使用情况。"),
    "commands.free.v1": ("get_memory_usage", "查看内存使用情况。"),
    "commands.ss.v1": ("list_listening_ports", "查看网络监听端口。"),
    "commands.uptime.v1": ("get_uptime", "查看系统运行时间。"),
}


def command_payload(operation):
    """沿用已验证的模型快照和系统提示词，命令工具不与告警工具混用。"""
    request = json.loads(payload(17))
    request["messages"][1]["content"] = COMMANDS[operation][1]
    request["tools"] = [dict(type="function",function=dict(name=name,description=phrase,
        parameters=dict(type="object",properties={},additionalProperties=False)))
        for name,phrase in COMMANDS.values()]
    request["parallel_tool_calls"] = False
    body = json.dumps(request,ensure_ascii=False,separators=(",",":")).encode()
    if len(body)>4096:
        raise ValueError("payload_size")
    return body


def command_proposal(operation, choice):
    """只核对上层已解码的工具提议，不能据此跳过计量、授权或任务协议。"""
    if not isinstance(choice,dict):
        raise InvalidProposal("invalid_choice")
    message = choice.get("message")
    calls = message.get("tool_calls") if isinstance(message,dict) else None
    if not isinstance(calls,list) or len(calls)!=1 or not isinstance(calls[0],dict):
        raise InvalidProposal("single_command_required")
    call = calls[0].copy()
    index = call.pop("index",0)
    if type(index) is not int or index!=0:
        raise InvalidProposal("invalid_index")
    normalized = dict(choice,message=dict(message,tool_calls=[call]))
    allowed = {COMMANDS[operation][0]}
    selected = parse_allowed(json.dumps(dict(choices=[normalized])).encode(),allowed)
    if selected!=allowed:
        raise InvalidProposal("wrong_command")
    return operation
