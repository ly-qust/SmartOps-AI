"""Linux 非特权只读适配器。本机登记范围独立于平台，拒绝额外参数和任意指令。"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

import httpx

from . import processes, services, fixed_ps
from .read_requests import poll_once

PROCESS = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,14}")
TYPES = {"processes.list": (PROCESS,32), "services.status": (services.UNIT,16)}


def validate(kind, names):
    if kind in fixed_ps.COMMANDS:
        return names == [kind]
    pattern, limit = TYPES[kind]
    return (isinstance(names,list) and 1 <= len(names) <= limit
            and all(isinstance(name,str) and pattern.fullmatch(name) for name in names)
            and len(set(names)) == len(names))


def read(kind, allowed, params):
    """每个进程只负责一个队列。即使平台配置错误，也不能扩大本地授权。"""
    names = params.get("ids")
    if (kind not in TYPES or set(params) != {"ids"} or not validate(kind,names)
            or not validate(kind,allowed) or not set(names).issubset(allowed)):
        return dict(status="restricted",items=[])
    return processes.collect(names) if kind=="processes.list" else services.collect(names)


def poll(http, identity, kind, allowed):
    if kind == fixed_ps.KIND and validate(kind, allowed):
        return poll_once(http, identity, kind, fixed_ps.collect, result_path="ps-result")
    if kind in fixed_ps.COMMANDS and validate(kind,allowed):
        def collect(params):
            return dict(fixed_ps.collect(params,kind),operation=kind)
        return poll_once(http,identity,kind,collect,result_path="system-result")
    if kind not in TYPES or not validate(kind,allowed):
        raise ValueError("invalid local scope")
    endpoint = "process-result" if kind=="processes.list" else "service-result"
    return poll_once(http,identity,kind,lambda params: read(kind,allowed,params),result_path=endpoint)


def main():
    from .transport import client
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir",type=Path,required=True)
    parser.add_argument("--ca",required=True)
    parser.add_argument("--type",choices=(*TYPES, *fixed_ps.COMMANDS),required=True)
    parser.add_argument("--allow",action="append",required=True,help="登记短进程名、完整服务名，或仅一次指定与 --type 相同的固定命令类型")
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid()==0:
        raise SystemExit("Non-root Linux account required")
    if not validate(args.type,args.allow):
        parser.error("Invalid allowlist")
    identity = args.state_dir/"identity.json"
    url = json.loads(identity.read_text())["url"]
    with client(url,args.ca) as http:
        while True:
            try:
                state = json.loads(identity.read_text())
                if state["url"] != url:
                    raise SystemExit("Agent origin changed")
                poll(http,state,args.type,args.allow)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401,403):
                    raise SystemExit("Agent authorization denied") from None
                print("Runtime request rejected",flush=True)
            except (httpx.TransportError,ValueError,OSError,OverflowError):
                print("Runtime reader unavailable",flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
