"""Read-only Linux reference sampler. Emit one JSON object per line."""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def cpu_ticks():
    # The last two fields (guest, guest_nice) are already in user and nice.
    fields = Path("/proc/stat").read_text().splitlines()[0].split()[1:9]
    return tuple(map(int, fields)) if len(fields) == 8 else None


def cpu_rate(previous, current):
    if current is None:
        return None, "missing"
    if previous is None:
        return None, "warmup"
    diffs = [b - a for a, b in zip(previous, current)]
    if min(diffs) < 0:
        return None, "reset"
    total = sum(diffs)
    if not total:
        return None, "missing"
    busy = total - diffs[3] - diffs[4]
    return 100 * busy / total, "valid"


def memory():
    values = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        name, _, size = line.partition(":")
        if name in ("MemTotal", "MemAvailable", "Cached"):
            values[name] = int(size.split()[0]) * 1024
    return {k: values.get(k) for k in ("MemTotal", "MemAvailable", "Cached")}


def filesystem():
    fs = os.statvfs("/")
    size = fs.f_frsize
    used = (fs.f_blocks - fs.f_bfree) * size
    free = fs.f_bavail * size
    return {"total_B": fs.f_blocks * size, "used_B": used, "available_B": free,
            "used_pct": 100 * used / (used + free) if used + free else None}


def network():
    result = {}
    for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
        key, _, text = line.rpartition(":")
        fields = text.split()
        result[key.strip()] = (int(fields[0]), int(fields[8]))
    return result


def rate(previous, current, seconds):
    if current is None:
        return None, "missing"
    if previous is None:
        return None, "warmup"
    if current < previous:
        return None, "reset"
    if seconds <= 0:
        return None, "missing"
    return (current - previous) / seconds, "valid"


def collect(previous):
    quality = {}

    def read(key, fn):
        try:
            value = fn()
        except PermissionError:
            quality[key] = "denied"
        except (OSError, IndexError, ValueError):
            quality[key] = "missing"
        else:
            quality[key] = "valid" if value is not None else "missing"
            return value
        return None

    ticks = read("ticks", cpu_ticks)
    net = read("network", network) or {}
    now = time.monotonic()
    old_time, old_ticks, old_net = previous or (now, None, {})
    seconds = now - old_time
    cpu, quality["cpu_pct"] = cpu_rate(old_ticks, ticks)
    interfaces = {}
    for key in sorted(net.keys() | old_net.keys()):
        record = {}
        for i, direction in enumerate(("rx", "tx")):
            value = net.get(key, (None, None))[i]
            last = old_net.get(key, (None, None))[i]
            speed, state = rate(last, value, seconds)
            record[direction] = {"bytes": value, "Bps": speed, "quality": state}
        interfaces[key] = record
    mem = read("memory", memory)
    if mem and None in mem.values():
        quality["memory"] = "partial"
    point = {
        "cpu_ticks": ticks, "cpu_pct": cpu, "load": read("load", os.getloadavg),
        "memory_B": mem, "root": read("root", filesystem),
        "interfaces": interfaces, "elapsed_s": seconds if previous else None,
        "quality": quality, "sampled_at": datetime.now(timezone.utc).isoformat(),
    }
    return point, (now, ticks, net)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--interval", type=float, default=2)
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Linux required")
    if not (2 <= args.count <= 3600 and 0.2 <= args.interval <= 60):
        parser.error("count: 2..3600, interval: 0.2..60 seconds")
    previous = None
    for index in range(args.count):
        if index:
            time.sleep(args.interval)
        point, previous = collect(previous)
        point.update(index=index, expected=args.count, interval_s=args.interval,
                     source="linux-proc-statvfs-v1")
        print(json.dumps(point, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
