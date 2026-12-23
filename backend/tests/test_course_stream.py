"""模拟供应商，仅在临时证书保护的本机 HTTPS 上验证增量边界。"""
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.course_stream import Stream, plan, MODEL, QUESTION, FACTS
from app.database import PRIVATE
from tests.test_sites import server


def frame(text="", reason=None, **fields):
    item = dict(id="fixed", model=MODEL, choices=[dict(index=0, delta=dict(content=text),
                                                      finish_reason=reason)])
    item.update(fields)
    return b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\r\n\r\n"


FIRST = frame("[E1] 故障")
LAST = frame("，原因待查", "stop")
USAGE = frame(choices=[], usage=dict(prompt_tokens=50, completion_tokens=10, total_tokens=60))
DONE = b"data: [DONE]\n\n"


def test_fixed_scope():
    requests = [json.loads(plan(i)) for i in range(1, 9)]
    assert all(r["model"] == MODEL and len(plan(i)) < 4096 for i,r in enumerate(requests,1))
    assert requests[2]["messages"][:2] == requests[1]["messages"]
    assert requests[2]["messages"][-1]["content"] == QUESTION
    assert requests[6]["messages"][-1]["content"] == FACTS
    assert requests[6]["stream_options"] == {"include_usage":True}
    assert "tools" not in requests[6]
    for i in (0,9,True,"7"):
        with pytest.raises(ValueError):
            plan(i)


def test_incremental_https():
    seen = threading.Event()

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.rfile.read(int(self.headers["Content-Length"])) != plan(7) or self.headers.get("Authorization"):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(FIRST)
            if seen.wait(4):
                self.wfile.write(LAST+USAGE+DONE)

    ctx = ssl.create_default_context(cafile=str(PRIVATE/"tls/ca.pem"))
    stream = Stream()
    texts = []
    with server(ThreadingHTTPServer, Provider, True) as web, httpx.Client(verify=ctx,trust_env=False) as client:
        with client.stream("POST",f"https://127.0.0.1:{web.server_port}/",content=plan(7)) as reply:
            reply.raise_for_status()
            for chunk in reply.iter_raw(chunk_size=1):
                for delta in stream.feed(chunk):
                    texts.append(delta)
                    seen.set()
    assert texts == ["[E1] 故障","，原因待查"]
    assert stream.finish() == (50,10)


@pytest.mark.parametrize("body", [
    FIRST+LAST+DONE, FIRST+LAST+USAGE+DONE[:-1], FIRST+LAST+USAGE+DONE+FIRST,
    FIRST[:-2]+LAST, FIRST+frame(model="other"), FIRST+frame(id="other"),
    frame(" ", "stop"), frame("\x7f"), FIRST.replace(b"[E1]",b"\\ud800"),
    FIRST.replace(b'"content"',b'"tool_calls"'), FIRST+frame(reason="length"),
    FIRST+LAST+USAGE.replace(b"60",b"61"), b"x"*32769,
])
def test_rejection_is_terminal(body):
    s = Stream()
    with pytest.raises(ValueError):
        list(s.feed(body))
        s.finish()
    with pytest.raises(ValueError):
        list(s.feed(FIRST+LAST+USAGE+DONE))
    with pytest.raises(ValueError):
        s.finish()
