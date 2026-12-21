"""Linux 进程快照。仅解析 /proc 的短名称与数字统计，绝不读取 cmdline、environ。"""
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import time

PROC = Path("/proc")
MAX_SCAN = 8192
MAX_ROWS = 180


@dataclass(frozen=True)
class Point:
    name: str
    pid: int
    start: int
    state: str
    ticks: int
    rss: int
    at: float


def parse(raw, allowed, page_size):
    # comm 内可包含空格和括号。右侧固定数字字段从最后一个右括号后开始。
    head, _, tail = raw.rpartition(b") ")
    pid, _, name = head.partition(b" (")
    if name not in allowed:
        return None
    fields = tail.split()
    return Point(name.decode("ascii"), int(pid), int(fields[19]), fields[0].decode("ascii"),
                 int(fields[11])+int(fields[12]), int(fields[21])*page_size, time.monotonic())


def scan(names, deadline, previous=None):
    allowed = {name.encode("ascii") for name in names}
    points = {}
    page_size = os.sysconf("SC_PAGE_SIZE")
    with os.scandir(PROC) as entries:
        for index, entry in enumerate(e for e in entries if e.name.isdecimal()):
            if index >= MAX_SCAN or time.monotonic() >= deadline:
                raise TimeoutError
            try:
                raw = (PROC/entry.name/"stat").read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                continue
            point = parse(raw,allowed,page_size)
            if point:
                points[point.pid,point.start] = point
            elif previous:
                # 进程可以重命名。仍是同一实例但已移出白名单时，不能误报为退出。
                fields = raw.rpartition(b") ")[2].split()
                previous.pop((int(entry.name),int(fields[19])),None)
    return points


def merge(first, second, boot, hz, total):
    """两个采样时点间 PID 可能复用。新实例预热，旧实例退出，不跨实例差分。"""
    rows = []
    for key in first.keys() | second.keys():
        prev, cur = first.get(key), second.get(key)
        point = cur or prev
        cpu = None
        quality = "exited" if not cur else "warmup"
        if cur and prev and cur.name == prev.name:
            elapsed = cur.at-prev.at
            if elapsed > 0 and cur.ticks >= prev.ticks:
                cpu = round(100*(cur.ticks-prev.ticks)/hz/elapsed, 2)
                quality = "valid"
            else:
                quality = "reset"
        rss = cur.rss if cur and cur.rss >= 0 else None
        rows.append(dict(name=point.name,pid=point.pid,
                         started=datetime.fromtimestamp(boot+point.start/hz,timezone.utc).isoformat(),
                         state=cur.state if cur else "exited",cpu=cpu,quality=quality,rss=rss,
                         memory_pct=round(100*rss/total,3) if rss is not None and total else None))
    # 超过回传预算时保留两个榜的前列。明确告知界面返回的是部分可见进程。
    if len(rows) > MAX_ROWS:
        selected = {}
        for metric in ("cpu","rss"):
            rank = sorted(rows,key=lambda r: (-(r[metric] if r[metric] is not None else -1),r["pid"],r["started"]))
            for row in rank[:MAX_ROWS//2]:
                selected[row["pid"],row["started"]] = row
        return list(selected.values()), True
    return sorted(rows,key=lambda r:(r["pid"],r["started"])), False


def collect(names):
    try:
        deadline = time.monotonic()+4
        hz = os.sysconf("SC_CLK_TCK")
        with (PROC/"stat").open("rb") as f:
            boot = next(int(line.split()[1]) for line in f if line.startswith(b"btime "))
        with (PROC/"meminfo").open("rb") as f:
            total = next(int(line.split()[1])*1024 for line in f if line.startswith(b"MemTotal:"))
        first = scan(names,deadline)
        time.sleep(.6)
        second = scan(names,deadline,first)
        items, truncated = merge(first,second,boot,hz,total)
        return dict(status="ok",items=items,truncated=truncated)
    except PermissionError:
        status = "restricted"
    except TimeoutError:
        status = "limit"
    except (OSError,ValueError,IndexError,OverflowError,StopIteration):
        status = "unavailable"
    return dict(status=status,items=[],truncated=False)
