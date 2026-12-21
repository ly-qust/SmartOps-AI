"""Linux 管理员独立运行一次。只导出固定 ID 白名单，禁止作为 Web/Agent 模块运行。"""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import socket
import tempfile
from datetime import datetime, timezone

ID = re.compile("[a-f0-9]{64}")


class ContainerMissing(Exception):
    """只表示引擎明确报告此容器不存在。Socket 缺失是来源故障。"""


class Engine(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(4)
        self.sock.connect("/var/run/docker.sock")


def fetch(cid, *, stats=False):
    """仅本地 Unix socket 两种 GET，绝不向调用方返回原始响应或错误正文。"""
    if not ID.fullmatch(cid):
        raise ValueError
    api = Engine("localhost")
    try:
        action = "stats?stream=false" if stats else "json"
        api.request("GET", f"/v1.45/containers/{cid}/{action}")
        response = api.getresponse()
        if response.status in (401, 403):
            raise PermissionError
        if response.status == 404:
            message = json.loads(response.read(2048)).get("message","")
            if message == f"No such container: {cid}":
                raise ContainerMissing
            raise OSError
        if response.status != 200:
            raise OSError
        data = response.read(2**20 + 1)
        if len(data) > 2**20:
            raise ValueError
        return json.loads(data)
    finally:
        api.close()


def usage(stats):
    """Docker 两次 CPU 计数差分，单核为 100%。内存含缓存，网络为接口累计。"""
    current, prev = stats["cpu_stats"], stats.get("precpu_stats", {})
    cpu = None
    if prev.get("system_cpu_usage") and prev.get("cpu_usage"):
        elapsed = current["system_cpu_usage"] - prev["system_cpu_usage"]
        delta = current["cpu_usage"]["total_usage"] - prev["cpu_usage"]["total_usage"]
        if elapsed > 0 and delta >= 0 and current.get("online_cpus"):
            cpu = round(100 * delta / elapsed * current["online_cpus"], 2)
    nets = stats.get("networks")
    return dict(at=stats["read"], cpu=cpu, memory=stats.get("memory_stats", {}).get("usage"),
                rx=sum(n["rx_bytes"] for n in nets.values()) if nets else None,
                tx=sum(n["tx_bytes"] for n in nets.values()) if nets else None)


def project(cid, raw):
    if raw["Id"] != cid:
        raise ValueError
    state, host, net = raw["State"], raw["HostConfig"], raw["NetworkSettings"]
    ports = []
    for target, bindings in (net.get("Ports") or {}).items():
        if not re.fullmatch(r"\d{1,5}/(tcp|udp|sctp)", target):
            raise ValueError
        ports.extend(f"{int(b['HostPort'])} → {target}" for b in bindings or [])
        if not bindings:
            ports.append(target)
    mounts = []
    for mount in raw["Mounts"]:
        # 只展示容器内目标、类型与读写关系，忽略 Source、驱动参数和宿主目录。
        dest = mount["Destination"]
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]{0,127}", dest):
            dest = "/…"
        mounts.append(f"{mount['Type']} {dest} {'rw' if mount['RW'] else 'ro'}")
    for dest, options in (host.get("Tmpfs") or {}).items():
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]{0,127}", dest):
            dest = "/…"
        mode = "ro" if "ro" in options.split(",") else "rw"
        mounts.append(f"tmpfs {dest} {mode}")
    image = re.sub(r"@sha256:[a-f0-9]{64}$", "", raw["Config"]["Image"])
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./:-]{0,155}", image):
        image = raw["Image"]
    since = state["StartedAt"]
    end = state["FinishedAt"]
    return dict(id=cid, name=raw["Name"].lstrip("/"), image=image, digest=raw["Image"],
                state=state["Status"], started=None if since.startswith("0001-") else since,
                finished=end if not state["Running"] and not end.startswith("0001-") else None,
                exit_code=state["ExitCode"] if state["Status"] in ("exited","dead","restarting") else None,
                ports=sorted(set(ports)), networks=sorted(net["Networks"]), mounts=mounts,
                memory_limit=host["Memory"] or None,
                cpu_limit=(host["NanoCpus"]/1e9 if host["NanoCpus"] else
                           host["CpuQuota"]/(host["CpuPeriod"] or 100000) if host["CpuQuota"] > 0 else None),
                sample=None)


def collect(ids):
    if not 1 <= len(ids) <= 8 or len(set(ids)) != len(ids) or not all(ID.fullmatch(i) for i in ids):
        raise ValueError
    items = []
    try:
        for cid in ids:
            try:
                item = project(cid, fetch(cid))
            except ContainerMissing:
                continue
            if item["state"] == "running":
                try:
                    stats = fetch(cid, stats=True)
                    if stats["id"] != cid:
                        raise ValueError
                    sample = usage(stats)
                    # 采样中重启时丢弃上一个实例的计数。
                    latest = project(cid, fetch(cid))
                    if latest["started"] == item["started"] and latest["state"] == "running":
                        latest["sample"] = sample
                    item = latest
                except PermissionError:
                    raise
                except ContainerMissing:
                    continue
                except (OSError, ValueError, KeyError, http.client.HTTPException):
                    pass
            items.append(item)
        status = "ok"
    except PermissionError:
        status, items = "restricted", []
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        status, items = "unavailable", []
    return dict(status=status, items=items, ids=ids, sampled_at=datetime.now(timezone.utc).isoformat())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("ids", nargs="+")
    args = parser.parse_args()
    folder = args.directory
    stat = folder.stat()
    if folder.is_symlink() or stat.st_uid != os.geteuid() or stat.st_mode & 0o027:
        raise SystemExit("Private exporter directory required")
    try:
        payload = json.dumps(collect(args.ids), ensure_ascii=False).encode()
        if len(payload) > 60000:
            raise ValueError
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            f.write(payload)
            os.fchmod(f.fileno(), 0o640)
        os.replace(f.name, folder/"containers.json")
    except (ValueError, OSError, TypeError, KeyError):
        raise SystemExit("Container export failed") from None


if __name__ == "__main__":
    main()
