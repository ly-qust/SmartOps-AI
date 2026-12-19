"""Offline delivery tests. No credentials, real storage or network required."""
import json
import logging
from unittest.mock import Mock

import httpx
import pytest


def receipt(batch, status=201):
    return httpx.Response(status, json={"batch_id": batch, "duplicate": status == 200,
                                       "received_at": "2026-01-01T00:00:02Z"})


@pytest.fixture
def run_batches(monkeypatch, caplog):
    from smartops_agent import transport

    caplog.set_level(logging.INFO, logger="smartops.agent")

    def run(responses, count=1):
        # Preload the bounded queue, then run the real sender until it next waits for data.
        path = Mock()
        path.read_text.return_value = '{"interval_s":15,"seq":0,"token":"test-only"}'
        replies = iter(responses)

        def respond(request):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        with httpx.Client(base_url="https://test.invalid", transport=httpx.MockTransport(respond)) as client:
            agent = transport.Reporter(client, path)
            for i in range(count):
                agent.enqueue({"batch_id": str(i)})
            # No artificial sleeps for retries. Finish after processing the last queued batch.
            original = agent.pending.get

            def take(timeout):
                if not agent.pending.qsize():
                    agent.stop.set()
                return original(timeout=0)

            monkeypatch.setattr(agent.pending, "get", take)
            monkeypatch.setattr(agent.stop, "wait", lambda seconds: agent.stop.is_set())
            agent.worker(agent.send_loop)
            code = agent.finish()
        assert next(replies, None) is None
        summaries = [json.loads(m.removeprefix("delivery ")) for m in caplog.messages
                     if m.startswith("delivery ")]
        assert len(summaries) == 1
        summary = summaries[0]
        assert summary["exit_code"] == code
        assert summary["sampled"] == count == sum(summary[k] for k in ("confirmed", "dropped", "unknown"))
        assert "test-only" not in caplog.text
        return code, summary

    return run


def test_no_confirmation_after_four_503s(run_batches):
    code, report = run_batches([httpx.Response(503) for _ in range(4)])
    assert code == 3
    assert report["confirmed"] == 0 and report["attempts"] == 4
    assert report["unknown"] == 1 and report["reasons"] == {"retry_exhausted": 1}


def test_partial_confirmation(run_batches):
    code, report = run_batches([receipt("0"), httpx.Response(422), receipt("2")], 3)
    assert code == 3 and report["confirmed"] == 2
    assert report["dropped"] == 1 and report["reasons"] == {"rejected": 1}


def test_timeout_then_duplicate_is_one_confirmation(run_batches):
    code, report = run_batches([httpx.ReadTimeout("lost reply"), receipt("0", 200)])
    assert code == 0 and report["attempts"] == 2
    assert report["confirmed"] == report["duplicates"] == 1


def test_previous_timeout_remains_unknown_on_auth_failure(run_batches):
    code, report = run_batches([httpx.ReadTimeout("timeout"), httpx.Response(401)], 3)
    assert code == 1 and report["unknown"] == 1 and report["dropped"] == 2
    assert report["reasons"] == {"rejected": 1, "shutdown": 2}


@pytest.mark.parametrize("bad", [
    httpx.Response(200, text="not json"), receipt("other"),
    httpx.Response(200, json={"batch_id": "0", "duplicate": False, "received_at": "2026-01-01T00:00:02Z"}),
    httpx.Response(201, json={"batch_id": "0", "duplicate": False}),
    httpx.Response(201, json={"batch_id": "0", "duplicate": False, "received_at": "bad"}),
])
def test_invalid_receipt_cannot_confirm(run_batches, bad):
    code, report = run_batches([bad])
    assert code == 3 and report["unknown"] == 1
    assert report["reasons"] == {"invalid_ack": 1}


def test_overflow_counts_even_when_remaining_batches_succeed(run_batches):
    code, report = run_batches([receipt(str(i)) for i in range(2, 22)], 22)
    assert code == 3 and report["confirmed"] == 20
    assert report["dropped"] == 2 and report["reasons"] == {"queue_full": 2}


def test_empty_run_cannot_succeed(run_batches):
    code, report = run_batches([], 0)
    assert code == 3 and report["attempts"] == 0


def test_explicit_rate_limits_never_count_as_unknown(run_batches):
    code, report = run_batches([httpx.Response(429) for _ in range(4)])
    assert code == 3 and report["dropped"] == 1
    assert report["reasons"] == {"retry_exhausted": 1}


def test_worker_failure_is_fatal_and_accounts_for_pending(run_batches, caplog):
    code, report = run_batches([RuntimeError("sensitive detail")], 2)
    assert code == 1 and report["unknown"] == report["dropped"] == 1
    assert report["reasons"] == {"send_error": 1, "shutdown": 1}
    assert "sensitive detail" not in caplog.text


@pytest.mark.parametrize("prior_timeout", [False, True])
def test_expiry_preserves_prior_uncertainty(monkeypatch, prior_timeout):
    from smartops_agent import transport

    path = Mock()
    path.read_text.return_value = '{"interval_s":15,"seq":0,"token":"test-only"}'
    agent = transport.Reporter(Mock(), path)
    clock = Mock()
    clock.monotonic.side_effect = [600, 601] if prior_timeout else [601]
    monkeypatch.setattr(transport, "time", clock)
    monkeypatch.setattr(agent.stop, "wait", lambda seconds: False)
    agent.http.post.side_effect = httpx.ReadTimeout("timeout")
    agent.send_snapshot(0, {"batch_id": "expired"})
    assert agent.delivery.attempts == int(prior_timeout)
    assert agent.delivery.unknown == int(prior_timeout)
    assert agent.delivery.dropped == int(not prior_timeout)
    assert agent.delivery.reasons == {"expired": 1}


@pytest.mark.parametrize("status, expected", [(201, 0), (422, 3), (403, 1), (503, 3)])
def test_run_waits_for_inflight_result(monkeypatch, status, expected):
    """Stop mid-request. The sender must account for its last response before exit."""
    from smartops_agent import transport

    def respond(request):
        agent.stop.set()
        return receipt("0") if status == 201 else httpx.Response(status)

    path = Mock()
    path.read_text.return_value = '{"interval_s":15,"seq":0,"token":"test-only"}'
    sampler = Mock()
    sampler.snapshot.return_value = {"batch_id": "0"}
    monkeypatch.setattr(transport, "Sampler", lambda: sampler)
    with httpx.Client(base_url="https://test.invalid", transport=httpx.MockTransport(respond)) as client:
        agent = transport.Reporter(client, path)
        monkeypatch.setattr(agent, "heartbeat_loop", lambda: None)
        assert agent.run(5) == expected
    assert agent.delivery.sampled == agent.delivery.attempts == 1
    assert agent.delivery.confirmed == int(status == 201)
    assert agent.delivery.unknown == int(status == 503)


def test_keyboard_interrupt_takes_precedence(monkeypatch):
    from smartops_agent import transport

    path = Mock()
    path.read_text.return_value = '{"interval_s":15,"seq":0,"token":"test-only"}'
    agent = transport.Reporter(Mock(), path)
    monkeypatch.setattr(agent, "heartbeat_loop", lambda: None)
    sampler = Mock()
    sampler.snapshot.side_effect = KeyboardInterrupt()
    monkeypatch.setattr(transport, "Sampler", lambda: sampler)
    assert agent.run(5) == 130
