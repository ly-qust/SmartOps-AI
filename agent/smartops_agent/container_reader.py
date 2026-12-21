"""低权限读取器。仅消费管理员预过滤的快照，不访问 Docker 或执行命令。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

import httpx

from .read_requests import poll_once

FIELDS = set("id name image digest state started finished exit_code ports networks mounts memory_limit cpu_limit sample".split())


def trusted(directory, before):
    # Linux 生产入口只接受 root 所有、读取组无写权且其他用户无权限的快照。
    parent = directory.stat()
    return os.name == "posix" and (before.st_uid == parent.st_uid == 0 and
                               not (before.st_mode | parent.st_mode) & 0o027)


def read(directory, params):
    """固定文件，拒绝符号链接、非普通文件、范围漂移及超龄快照。"""
    if set(params) != {"ids"} or not isinstance(params["ids"], list):
        raise ValueError("invalid selection")
    ids = params["ids"]
    if not 1 <= len(ids) <= 8 or not all(isinstance(i,str) and re.fullmatch("[a-f0-9]{64}",i) for i in ids):
        raise ValueError("invalid IDs")
    path = directory / "containers.json"
    try:
        before = path.lstat()
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or directory.is_symlink()
                or not trusted(directory, before)):
            raise PermissionError
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                raise PermissionError
            raw = stream.read(60001)
        if len(raw) > 60000:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data,dict) or not isinstance(data.get("ids"),list):
            raise ValueError
        if set(data) != {"ids", "status", "items", "sampled_at"} or sorted(data["ids"]) != sorted(ids):
            raise PermissionError
        at = datetime.fromisoformat(data["sampled_at"])
        if not -5 <= (datetime.now(timezone.utc)-at).total_seconds() <= 60:
            return {"status":"stale","items":[]}
        items = data["items"]
        if not isinstance(items, list) or len(items) > len(ids):
            raise ValueError
        for item in items:
            if not isinstance(item,dict) or set(item) != FIELDS or item["id"] not in ids:
                raise PermissionError
            if item["sample"] is not None and (not isinstance(item["sample"],dict)
                    or set(item["sample"]) != {"at","cpu","memory","rx","tx"}):
                raise PermissionError
            for key in ("ports","networks","mounts"):
                if not isinstance(item[key],list) or not all(isinstance(v,str) for v in item[key]):
                    raise ValueError
            if any(isinstance(v,(dict,list)) for k,v in item.items() if k not in ("sample","ports","networks","mounts")):
                raise ValueError
            if item["sample"] and any(isinstance(v,(dict,list)) for v in item["sample"].values()):
                raise ValueError
        if data["status"] not in ("ok","restricted","unavailable") or (data["status"] != "ok" and items):
            raise ValueError
        return dict(status=data["status"], sampled_at=at.isoformat(), items=items)
    except PermissionError:
        return {"status":"restricted","items":[]}
    except (OSError, TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return {"status":"unavailable","items":[]}


def poll(http, identity, directory):
    return poll_once(http, identity, "containers.list", lambda params: read(directory, params),
                     result_path="container-result")


def require_isolated():
    """容器快照和事件读取进程均不能拥有引擎访问权限。"""
    if not sys.platform.startswith("linux") or os.geteuid() == 0 or os.access("/var/run/docker.sock", os.W_OK):
        raise SystemExit("Isolated Linux reader required")
    import grp
    try:
        if grp.getgrnam("docker").gr_gid in {*os.getgroups(), os.getegid()}:
            raise SystemExit("Docker group membership forbidden")
    except KeyError:
        pass


def main():
    from .transport import client
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--ca", required=True)
    args = parser.parse_args()
    require_isolated()
    identity = args.state_dir / "identity.json"
    url = json.loads(identity.read_text())["url"]
    with client(url, args.ca) as http:
        while True:
            try:
                state = json.loads(identity.read_text())
                if state["url"] != url:
                    raise SystemExit("Agent origin changed")
                poll(http, state, args.directory)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401,403):
                    raise SystemExit("Agent authorization denied") from None
                print("Container request rejected", flush=True)
            except (httpx.TransportError, ValueError, OverflowError):
                print("Container reader unavailable", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
