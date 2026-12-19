"""Bounded FIFO for snapshots waiting to be sent."""
from collections import deque
from queue import Empty
from threading import Condition


class SnapshotQueue:
    def __init__(self, maxsize: int):
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self._items = deque(maxlen=maxsize)
        self._ready = Condition()
        self._overflow_drops = 0

    def put_latest(self, item: tuple[float, dict]) -> tuple[float, dict] | None:
        """Append without waiting for space and return the displaced item, if any."""
        with self._ready:
            # 满时 deque.append 自动淘汰队首。读取旧项到追加完成之间，发送线程不能取走队首。
            displaced = self._items[0] if len(self._items) == self._items.maxlen else None
            self._items.append(item)
            if displaced is not None:
                self._overflow_drops += 1
            self._ready.notify()
            return displaced

    def get(self, timeout: float | None = None) -> tuple[float, dict]:
        with self._ready:
            # 空队列等待时释放锁，唤醒后重新检查，以免空取。
            if not self._ready.wait_for(lambda: bool(self._items), timeout):
                raise Empty
            return self._items.popleft()

    def qsize(self) -> int:
        with self._ready:
            return len(self._items)

    @property
    def overflow_drops(self) -> int:
        with self._ready:
            return self._overflow_drops
