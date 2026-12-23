"""集中验收的固定合成上下文及供应商增量协议。此模块不建立连接、不读凭据或账本。"""
import json

from .course_tools import command_payload
from .qwen_stream import Stream as Stream
from .qwen_contract import MODEL, OUTPUT_LIMIT, payload

# 这里没有主机标识、用户原文、真实工具回传、日志、时间或语音。
QUESTION = "还有多少可用内存？"
FACTS = "以下为虚构演习。E1：网站触发检查返回 HTTP 503。E2：入口记录唯一匹配，无上游响应码。E3：故障前没有可用主机采样。"
INSTRUCTION = "仅用给定合成证据，以中文分列事实、可能原因、证据缺口与人工下一步。事实标注[E1]等编号。不要编造根因、命令、地址或链接。"


def plan(number):
    """固定八个名额。只构造待批准的字节串，未接入在线调用入口。"""
    if type(number) is not int or not 1<=number<=8:
        raise ValueError("case")
    if number==6:
        return payload(15)
    if number==7:
        return json.dumps(dict(model=MODEL,stream=True,stream_options={"include_usage":True},
            enable_thinking=False,max_tokens=OUTPUT_LIMIT,messages=[
                dict(role="system",content=INSTRUCTION),dict(role="user",content=FACTS)]),
            ensure_ascii=False,separators=(",",":")).encode()
    op={1:"df",2:"free",3:"free",4:"ss",5:"uptime",8:"ps"}[number]
    raw=command_payload(f"commands.{op}.v1")
    if number!=3:
        return raw
    request=json.loads(raw)
    request["messages"] += [dict(role="assistant",content="已选择内存查询。"),
                             dict(role="user",content=QUESTION)]
    return json.dumps(request,ensure_ascii=False,separators=(",",":")).encode()
