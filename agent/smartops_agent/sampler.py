"""Linux telemetry only. No HTTP, credentials, persistence or scheduling here."""
# 本模块只负责读取系统状态与计算指标。调用方决定打印快照还是交给 Reporter 上报。
import hashlib
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psutil
from .details import Details


# 快照和心跳用 UTC 标记事件发生时间。计算经过的秒数时另用单调时钟。
def timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# 注册时向平台描述本机环境，version 表示 Agent 版本。
def inventory():
    return {"hostname": platform.node(), "os": platform.platform(terse=True)[:128], "version": "0.1.0"}


# 调用无参读取函数，统一返回（值，质量标记）。保留真实的 0，读取失败时用 None 和原因表示。
def read(fn):
    try:
        result = fn()
        return (result, "valid") if result is not None else (None, "missing")
    except (PermissionError, psutil.AccessDenied):
        return None, "denied"
    except (NotImplementedError, AttributeError):
        return None, "unsupported"
    except (OSError, psutil.Error, ValueError, IndexError):
        return None, "missing"


# 网卡速率（字节/秒）= 累计字节增量 ÷ 实际间隔。首点无基准，计数回退时也不能推算速率。
def rate(previous, current, elapsed):
    if previous is None:
        return None, "warmup"
    if current < previous:
        return None, "reset"
    if elapsed <= 0:
        return None, "missing"
    return (current - previous) / elapsed, "valid"


# 对 Linux CPU 前八项累计时间做差。按本项目口径，从总增量扣除 idle 和 iowait 后计算忙碌百分比。
def cpu_delta(old, new):
    if old is None:
        return None, "warmup"
    delta = [b - a for a, b in zip(old, new)]
    if min(delta) < 0:
        return None, "reset"
    total = sum(delta)
    if not total:
        return None, "missing"
    return max(0, min(100, 100 * (total - delta[3] - delta[4]) / total)), "valid"


# 用设备、文件系统类型和文件系统 ID 的摘要区分根盘，避免直接上报底层设备路径。
def root_id():
    # Distinguish the mounted device and filesystem, without sending the backing path.
    part = next((p for p in psutil.disk_partitions(all=True) if p.mountpoint == "/"), None)
    if not part:
        return None
    identity = f"{part.device}:{part.fstype}:{os.statvfs('/').f_fsid}"
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


# 组装根文件系统设备行。容量与身份分别读取，身份缺失时仍保留可用的容量指标。
def root_device():
    disk, reason = read(lambda: psutil.disk_usage("/"))
    fsid, fs_reason = read(root_id)
    metrics = {key: getattr(disk, attr) if disk else None for key, attr in (
        ("fs_total_bytes", "total"), ("fs_used_bytes", "used"),
        ("fs_free_bytes", "free"), ("fs_pct", "percent"))}
    quality = {key: reason for key in metrics if metrics[key] is None}
    metrics["filesystem_id"] = fsid
    if fsid is None:
        quality["filesystem_id"] = fs_reason
    return dict(kind="filesystem", device_key="/", metrics=metrics, quality=quality)


# 一个采样循环复用一个实例，保存上一轮 CPU 时间、各网卡计数和读数时刻，供下一轮差分。
class Sampler:
    def __init__(self):
        self.cpu = None
        self.network = {}
        self.last = None
        self.details = Details()

    # 按网卡分别计算收发速率。关闭自动回绕修正，让 rate() 能识别计数器回退。
    def interfaces(self):
        current, reason = read(lambda: psutil.net_io_counters(pernic=True, nowrap=False))
        now = time.monotonic()
        elapsed = (now-self.last) if self.last is not None else 0
        rows = []
        current = current or {}
        # 取两轮网卡名的并集，让消失的网卡在本轮显式标为缺失，新网卡的速率先预热。
        for key in sorted(current.keys() | self.network.keys()):
            if key in {"lo", "loopback0"}:
                continue
            values, quality = {}, {}
            for prefix, attr in (("rx", "bytes_recv"), ("tx", "bytes_sent")):
                field = prefix + "_bytes"
                total = getattr(current.get(key), attr, None)
                values[field] = total
                if total is None:
                    speed, state = None, reason if reason != "valid" else "missing"
                    quality[field] = state
                else:
                    speed, state = rate(getattr(self.network.get(key), attr, None), total, elapsed)
                values[field + "_s"] = speed
                if state != "valid":
                    quality[field + "_s"] = state
            rows.append(dict(kind="network", device_key=key, metrics=values, quality=quality))
        self.last, self.network = now, current
        # 没有可展示的网卡时，仍返回带质量标记的占位行，避免把无法采集解释成零流量。
        if not rows:
            state = reason if reason != "valid" else "missing"
            names = ("rx_bytes", "tx_bytes", "rx_bytes_s", "tx_bytes_s")
            rows.append(dict(kind="network", device_key="unavailable",
                             metrics=dict.fromkeys(names), quality=dict.fromkeys(names, state)))
        return rows

    # 主线程每轮调用一次，返回主机指标、设备明细和质量标记。interval 是配置周期（秒），不代替实测间隔。
    def snapshot(self, interval):
        metrics, quality = {}, {}

        # 把读取结果拆到两个字段，只有缺值时才需要在 quality 中解释原因。
        def set_value(key, pair):
            value, reason = pair
            metrics[key] = value
            if value is None:
                quality[key] = reason

        ticks, reason = read(lambda: tuple(psutil.cpu_times())[:8])
        set_value("cpu_pct", cpu_delta(self.cpu, ticks) if ticks else (None, reason))
        previous = self.cpu
        self.cpu = ticks
        set_value("cpu_count", read(lambda: psutil.cpu_count(logical=True)))
        loads, reason = read(os.getloadavg)
        for i, field in enumerate(("load_1", "load_5", "load_15")):
            set_value(field, (loads[i] if loads else None, reason))
        for prefix, fn, attr in (("mem", psutil.virtual_memory, "available"),
                                 ("swap", psutil.swap_memory, "used")):
            stats, reason = read(fn)
            total = stats.total if stats else None
            value = getattr(stats, attr) if stats else None
            set_value(prefix + "_total_bytes", (total, reason))
            set_value(f"{prefix}_{attr}_bytes", (value, reason))
            # 内存用总量减可用量估算占用，Swap 直接取已用量。总量为零时不计算百分比。
            if total:
                used = total-value if prefix == "mem" else value
                set_value(prefix + "_pct", (100*used/total, "valid"))
            else:
                set_value(prefix + "_pct", (None, "unsupported" if total == 0 else reason))
        set_value("uptime_s", read(lambda: float(Path("/proc/uptime").read_text().split()[0])))
        devices = [root_device(), *self.interfaces()]
        extra = self.details.collect(read, cpu_delta)
        for index, name in ((0, "user"), (2, "system")):
            extra[name+"_s"] = ticks[index] if ticks else None
            extra[name+"_pct"] = None
            if previous and ticks and metrics["cpu_pct"] is not None:
                extra[name+"_pct"] = 100*(ticks[index]-previous[index])/(sum(ticks)-sum(previous))
        # 批次号在采样时生成。send_loop() 重试复用整份快照，平台可按设备绑定与批次号查重。
        return dict(schema_version=1, batch_id=str(uuid4()), sampled_at=timestamp(),
                    interval_s=interval, metrics=metrics, devices=devices, quality=quality, details=extra)
