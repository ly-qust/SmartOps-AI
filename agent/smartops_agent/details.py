"""只读 Linux 明细。保留相邻计数做差，不上传连接端点、命令行或环境变量。"""
import os
import socket
import time

import psutil


def difference(old, new, seconds):
    return (new-old)/seconds if old is not None and new >= old and seconds > 0 else None


class Details:
    def __init__(self):
        self.cores = []
        self.blocks = {}
        self.at = None

    def collect(self, read, cpu_delta):
        now = time.monotonic()
        dt = now-self.at if self.at else 0
        quality = {}

        def collect_one(name, fn):
            value, reason = read(fn)
            if value is None:
                quality[name] = reason
            return value

        ticks = collect_one("cores", lambda: psutil.cpu_times(percpu=True))
        cores = [tuple(t)[:8] for t in (ticks or [])[:1024]]
        cpu = [cpu_delta(self.cores[i] if len(self.cores)==len(cores) else None,t)[0]
               for i,t in enumerate(cores)]
        self.cores = cores
        if ticks and len(ticks)>1024:
            quality["cores"] = "truncated"
        counters = collect_one("blocks", lambda: psutil.disk_io_counters(perdisk=True, nowrap=False))
        if counters and len(counters)>256:
            quality["blocks"] = "truncated"
        blocks = {}
        for name, cur in list((counters or {}).items())[:256]:
            prev = self.blocks.get(name)
            row = {}
            for op in ("read", "write"):
                for field in ("bytes", "count", "time"):
                    key = op+"_"+field
                    row[key] = difference(getattr(prev,key,None), getattr(cur,key), dt)
                # 两个差分速率相除得到每次操作的毫秒耗时，零次操作时无定义。
                duration = row.pop(op+"_time")
                count = row[op+"_count"]
                row[op+"_ms"] = duration/count if count and duration is not None else None
            blocks[name] = row
        self.at, self.blocks = now, counters or {}
        interfaces = collect_one("ipv4", psutil.net_if_addrs)
        if interfaces and len(interfaces)>512:
            quality["ipv4"] = "truncated"
        ipv4 = {name:a.address for name, addresses in list((interfaces or {}).items())[:512]
                for a in addresses if a.family==socket.AF_INET and not a.address.startswith("127.")}
        mounts = {}
        for path in ("/home", "/var", "/boot", "/data"):
            if os.path.ismount(path):
                stat = collect_one(path, lambda: psutil.disk_usage(path))
                if stat:
                    mounts[path] = dict(total=stat.total,used=stat.used,free=stat.free,pct=stat.percent)
        return dict(cores=cpu,blocks=blocks,ipv4=ipv4,mounts=mounts,
                    cached_bytes=collect_one("cached_bytes", lambda: psutil.virtual_memory().cached),
                    processes=collect_one("processes", lambda: len(psutil.pids())),
                    connections=collect_one("connections", lambda: len(psutil.net_connections(kind="inet"))),
                    quality=quality)
