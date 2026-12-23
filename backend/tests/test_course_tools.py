import json

import pytest

from app import course_tools as course, runtime_reads
from app.function_calling import InvalidProposal
from app.qwen_contract import MODEL, SYSTEM


@pytest.mark.parametrize("kind",runtime_reads.COMMANDS)
def test_fixed_course_proposal(kind):
    body = json.loads(course.command_payload(kind))
    name,phrase = course.COMMANDS[kind]
    assert runtime_reads.INTENTS[phrase[:-1]]==kind
    assert body["model"]==MODEL and not body["parallel_tool_calls"]
    assert body["messages"]==[dict(role="system",content=SYSTEM),dict(role="user",content=phrase)]
    assert len(body["tools"])==5 and all(not t["function"]["parameters"]["properties"] for t in body["tools"])
    call = dict(index=0,type="function",function=dict(name=name,arguments="{}"))
    def verify(*calls):
        return course.command_proposal(kind,dict(finish_reason="tool_calls",
            message=dict(role="assistant",tool_calls=list(calls))))
    assert verify(call)==kind
    other = next(n for n,_ in course.COMMANDS.values() if n!=name)
    for malformed in ((dict(call,index=False),),(call,call),
                      (dict(call,function=dict(name=other,arguments="{}")),),
                      (dict(call,function=dict(name=name,arguments='{"args":"| cat"}')),)):
        with pytest.raises(InvalidProposal):
            verify(*malformed)
