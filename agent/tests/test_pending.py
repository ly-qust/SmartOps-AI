from collections import deque
from concurrent.futures import ThreadPoolExecutor
from queue import Empty
from threading import Barrier, Event

import pytest

from smartops_agent.pending import SnapshotQueue


def point(number):
    return (float(number), {"batch_id": number})


def test_bounded_fifo():
    with pytest.raises(ValueError):
        SnapshotQueue(0)
    pending = SnapshotQueue(20)
    for i in range(20):
        assert pending.put_latest(point(i)) is None
    assert pending.overflow_drops == 0
    for i in range(20, 100):
        assert pending.put_latest(point(i)) == point(i - 20)
    assert pending.overflow_drops == 80
    assert [pending.get(timeout=0) for _ in range(20)] == list(map(point, range(80, 100)))
    with pytest.raises(Empty):
        pending.get(timeout=0.01)


def test_waiting_consumer_wakes_on_append(monkeypatch):
    pending = SnapshotQueue(1)
    waiting = Event()
    wait = pending._ready.wait

    def observe_wait(timeout):
        waiting.set()
        assert wait(timeout), "consumer timed out instead of receiving a notification"
        return True

    monkeypatch.setattr(pending._ready, "wait", observe_wait)
    with ThreadPoolExecutor(max_workers=1) as worker:
        consumer = worker.submit(pending.get, timeout=5)
        assert waiting.wait(5)
        assert pending.put_latest(point(0)) is None
        assert consumer.result(timeout=5) == point(0)


def test_consumer_cannot_interrupt_full_replacement():
    """Pause precisely after the producer selects the oldest batch."""
    appending, checked = Event(), Event()
    pending = SnapshotQueue(2)

    class PausedAppend(deque):
        def append(self, item):
            appending.set()
            assert checked.wait(5)
            super().append(item)

    pending._items = PausedAppend([point(0), point(1)], maxlen=2)
    with ThreadPoolExecutor(max_workers=1) as worker:
        replacement = worker.submit(pending.put_latest, point(2))
        try:
            assert appending.wait(5)
            # Nonblocking probe from the consumer thread, never sleep to guess timing.
            acquired = pending._ready.acquire(blocking=False)
            if acquired:
                pending._ready.release()
            assert not acquired
        finally:
            checked.set()
        assert pending.get(timeout=5) == point(1)
        assert replacement.result(timeout=5) == point(0)
    assert pending.get(timeout=0) == point(2)
    assert pending.overflow_drops == 1


def test_concurrent_backlog_accounts_for_every_batch():
    pending = SnapshotQueue(20)
    start = Barrier(2, timeout=5)
    rounds = 500

    def consume():
        taken = []
        for _ in range(rounds):
            start.wait()
            taken.append(pending.get(timeout=5))
        return taken

    dropped = []
    with ThreadPoolExecutor(max_workers=1) as worker:
        consumer = worker.submit(consume)
        for i in range(rounds):
            start.wait()
            for number in (2 * i, 2 * i + 1):
                displaced = pending.put_latest(point(number))
                if displaced is not None:
                    dropped.append(displaced)
        taken = consumer.result(timeout=5)

    waiting = [pending.get(timeout=0) for _ in range(pending.qsize())]
    assert len(waiting) in (19, 20)
    assert len(dropped) == pending.overflow_drops
    assert taken + waiting == sorted(taken + waiting)
    assert dropped == sorted(dropped)
    assert sorted(taken + dropped + waiting) == list(map(point, range(2 * rounds)))
