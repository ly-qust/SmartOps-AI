import sys
import json
from threading import Event

import pytest
import httpx

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),reason="Linux file locks")


def reporter(tmp_path,fn):
    from smartops_agent.transport import Reporter
    path=tmp_path/"state.json"
    path.write_text(json.dumps({"interval_s":15,"seq":10,"token":"test-only"}))
    client=httpx.Client(base_url="https://test.invalid",transport=httpx.MockTransport(fn))
    return Reporter(client,path)


def test_queue_bound_and_revoke(tmp_path):
    agent=reporter(tmp_path,lambda request:httpx.Response(401))
    for i in range(23):
        agent.enqueue({"batch_id":i})
    assert agent.pending.qsize()==20
    assert agent.pending.get()[1]["batch_id"]==3
    agent.send_loop()
    assert agent.fatal and agent.stop.is_set()


def test_retries_same_payload(tmp_path,monkeypatch):
    requests=[]
    def fail(request):
        requests.append(request.content)
        if len(requests)==4:
            agent.stop.set()
        return httpx.Response(503)
    agent=reporter(tmp_path,fail)
    waits=[]
    monkeypatch.setattr(agent.stop,"wait",waits.append)
    agent.enqueue({"batch_id":"test"})
    agent.send_loop()
    assert len(requests)==4 and len(set(requests))==1
    assert waits==[1,2,4]


def test_sequence_persisted_before_send(tmp_path):
    def inspect(req):
        assert json.loads(agent.path.read_text())["seq"]==11
        assert json.loads(req.content)["seq"]==11
        agent.stop.set()
        return httpx.Response(200)
    agent=reporter(tmp_path,inspect)
    agent.heartbeat_loop()


def test_overflow_during_slow_send(tmp_path, caplog):
    """The in-flight batch is outside the 20 waiting slots, even during I/O."""
    from concurrent.futures import ThreadPoolExecutor

    sending, release = Event(), Event()

    def slow_response(request):
        assert json.loads(request.content)["batch_id"] == 0
        sending.set()
        assert release.wait(5)
        agent.stop.set()
        return httpx.Response(201, json={"batch_id": 0, "duplicate": False,
                                         "received_at": "2026-01-01T00:00:02Z"})

    agent = reporter(tmp_path, slow_response)
    for i in range(20):
        agent.enqueue({"batch_id": i})
    with agent.http, ThreadPoolExecutor(max_workers=1) as worker:
        sender = worker.submit(agent.send_loop)
        try:
            assert sending.wait(5)
            agent.enqueue({"batch_id": 20})  # Sender already freed a slot.
            assert agent.pending.qsize() == 20
            assert not caplog.records
            agent.enqueue({"batch_id": 21})  # Only batch 1 can be displaced.
        finally:
            release.set()
        sender.result(timeout=5)
    assert agent.pending.overflow_drops == 1
    assert [agent.pending.get(timeout=0)[1]["batch_id"] for _ in range(20)] == list(range(2, 22))
    assert caplog.messages == ["snapshot dropped reason=queue_full batch=1"]
