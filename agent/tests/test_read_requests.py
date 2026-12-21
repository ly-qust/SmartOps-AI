"""合成领取响应，验证分发、回传和监控线程隔离。"""
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest

from smartops_agent import log_reader, transport
from smartops_agent.read_requests import poll_once


def task(**changes):
    now = datetime.now(timezone.utc)
    return dict(dict(type="logs.tail", read_id=str(uuid4()), lease_id=str(uuid4()),
                     expires_at=(now + timedelta(seconds=15)).isoformat(), max_bytes=65536,
                     params=dict(source="edge", ids=[str(uuid4())], code=None,
                                 start=(now - timedelta(seconds=1)).isoformat(), end=now.isoformat())),
                **changes)


def client(handler):
    return httpx.Client(base_url="https://localhost/", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("changes", [
    {"type": "containers.list"}, {"max_bytes": True}, {"max_bytes": 65537},
    {"lease_id": "invalid"}, {"read_id": "../"}, {"command": "invalid"},
    {"params": []}, {"expires_at": "invalid"},
])
def test_invalid_envelope(changes):
    adapter = Mock()
    with client(lambda _: httpx.Response(200, json=task(**changes))) as http:
        with pytest.raises(ValueError):
            poll_once(http, {"token": ""}, "logs.tail", adapter)
    adapter.assert_not_called()


def test_expired_and_empty():
    adapter = Mock()
    for response in (httpx.Response(204), httpx.Response(200, json=task(expires_at="2000-01-01T00:00:00Z"))):
        with client(lambda _: response) as http:
            assert not poll_once(http, {"token": ""}, "logs.tail", adapter)
    adapter.assert_not_called()


def test_stale_result_is_not_success():
    calls = []
    def handle(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(200, json=task())
        return httpx.Response(409)
    with client(handle) as http:
        assert not poll_once(http, {"token": ""}, "logs.tail", lambda _: {"entries": [], "status": "ok"})
    assert len(calls) == 2


def test_log_parameters(monkeypatch):
    read = Mock()
    monkeypatch.setattr(log_reader, "read", read)
    for change in (dict(path="invalid"), dict(ids=[]), dict(code=True), dict(start="2026-01-01")):
        job = task()
        job["params"].update(change)
        with client(lambda _: httpx.Response(200, json=job)) as http:
            with pytest.raises(ValueError):
                log_reader.poll(http, {"token": ""}, "edge", None)
    read.assert_not_called()


def test_retry_identical_bytes_and_limit():
    calls = []
    job = task(type="services.status", params={})
    adapter = Mock(return_value={"status": "ok", "entries": ["中文"]})

    def handle(request):
        if request.url.path.endswith("/claim"):
            assert json.loads(request.content) == {"type": "services.status"}
            return httpx.Response(200, json=job)
        calls.append(request.content)
        if len(calls) == 1:
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(204)

    with client(handle) as http:
        assert poll_once(http, {"token": ""}, "services.status", adapter)
        adapter.assert_called_once_with({})
        job["max_bytes"] = 1
        with pytest.raises(ValueError, match="too large"):
            poll_once(http, {"token": ""}, "services.status", adapter)
    assert len(calls) == 2 and calls[0] == calls[1]


def test_blocked_adapter_does_not_block_reporter(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def blocked(params):
        started.set()
        assert release.wait(10)
        return {"status": "ok", "entries": []}

    def handle(request):
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json=task())
        return httpx.Response(204)

    state = tmp_path / "identity.json"
    state.write_text(json.dumps(dict(interval_s=15, seq=0, token="")))
    if sys.platform != "linux":
        # Windows 没有 Linux 负载接口和文件锁，只验心跳调度及快照入队。
        monkeypatch.setattr(transport, "save", lambda *_: None)
        monkeypatch.setattr(transport.Sampler, "snapshot", lambda *_: {"batch_id": str(uuid4())})
    with client(handle) as http, ThreadPoolExecutor(max_workers=3) as pool:
        report = transport.Reporter(Mock(), state)
        def heartbeat(*args, **kwargs):
            report.stop.set()
            return httpx.Response(204)
        report.http.post.side_effect = heartbeat
        pending = pool.submit(poll_once, http, report.state, "logs.tail", blocked)
        try:
            assert started.wait(3)
            beat = pool.submit(report.heartbeat_loop)
            sample = pool.submit(transport.Sampler().snapshot, report.interval)
            report.enqueue(sample.result(timeout=5))
            beat.result(timeout=2)
            assert report.state["seq"] == 1 and report.delivery.sampled == 1
            assert not pending.done()
        finally:
            report.stop.set()
            release.set()
        assert pending.result(timeout=2)
