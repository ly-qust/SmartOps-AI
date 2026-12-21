"""独立的单源日志进程。只认本机登记的 access.log，任务中没有路径或命令。"""
import argparse
import json
import os
import re
import secrets
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx

from .read_requests import poll_once

LINE = re.compile(rb'(\d{10}\.\d{3}) ([a-z][a-z0-9_-]{0,31}) ([a-f0-9-]{36}|-) ([1-5]\d\d) ([1-5]\d\d|-)')
MAX_BYTES = 1024 * 1024


def read(path, source, params):
    """固定读取打开时的文件长度。宁可报告截断，也不在不完整范围证明唯一性。"""
    deadline = time.monotonic()+2
    if source != params["source"] or path.name != "access.log":
        return "restricted", []
    begin,end = (datetime.fromisoformat(params[k]).timestamp() for k in ("start","end"))
    ids = {str(UUID(r)) for r in params["ids"]}
    if not 0 < end-begin <= 60 or not 1 <= len(ids) <= 3:
        return "restricted", []
    try:
        before = path.lstat()
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1
                or path.resolve() != path.absolute()):
            return "restricted", []
        flags = os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0) | getattr(os,"O_BINARY",0)
        with os.fdopen(os.open(path,flags),"rb") as stream:
            info = os.fstat(stream.fileno())
            if not os.path.samestat(before,info) or not stat.S_ISREG(info.st_mode):
                return "rotated", []
            stream.seek(max(0,info.st_size-MAX_BYTES))
            raw = stream.read(min(info.st_size,MAX_BYTES))
            if not os.path.samestat(info,path.lstat()):
                return "rotated", []
            if len(raw)!=min(info.st_size,MAX_BYTES) or path.stat().st_size<info.st_size or (raw and not raw.endswith(b"\n")):
                return "truncated", []
    except PermissionError:
        return "restricted", []
    except (OSError,RuntimeError):
        return "unavailable", []
    lines = raw.splitlines()
    partial = len(lines)>4096 or len(raw)<info.st_size
    if len(raw)<info.st_size:
        lines=lines[1:]
    selected=[]
    # 日志格式只接受固定五列。无法识别的行不能偷偷丢掉后宣称唯一命中。
    oldest=None
    for line in lines[-4096:]:
        if time.monotonic()>deadline:
            return "timeout", []
        m=LINE.fullmatch(line)
        if not m:
            return "invalid", []
        ts,site,rid,status,upstream=(x.decode('ascii') for x in m.groups())
        if oldest is None:
            oldest=float(ts)
        if site!=source or not begin<=float(ts)<end:
            continue
        if rid not in ids and not (rid=='-' and int(status)==params["code"]):
            continue
        selected.append(dict(at=datetime.fromtimestamp(float(ts),timezone.utc).isoformat(),source=source,
                             request_id=None if rid=='-' else rid,status=int(status),
                             upstream=None if upstream=='-' else int(upstream)))
        if len(selected)>64:
            return "truncated", []
    if time.monotonic()>deadline:
        return "timeout", []
    if partial and (oldest is None or oldest>=begin):
        return "truncated", []
    return "ok",selected


def poll(http, identity, source, path):
    """路径只来自本机配置。先校验固定参数，再调用单源读取器。"""
    def read_log(params):
        if set(params) != {"source", "start", "end", "ids", "code"}:
            raise ValueError("invalid log parameters")
        ids, code = params["ids"], params["code"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 3
                or not all(isinstance(rid, str) and len(rid) == 36 for rid in ids)
                or (code is not None and (type(code) is not int or not 100 <= code <= 599))):
            raise ValueError("invalid log parameters")
        for key in ("start", "end"):
            value = params[key]
            if not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is None:
                raise ValueError("invalid log time")
        status, entries = read(path, source, params)
        return {"status": status, "entries": entries}

    return poll_once(http, identity, "logs.tail", read_log, source=source)


def main():
    from .transport import client
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir",required=True,type=Path)
    parser.add_argument("--ca",required=True)
    parser.add_argument("--source",required=True)
    parser.add_argument("--directory",required=True,type=Path)
    args=parser.parse_args()
    path=args.directory.absolute()/"access.log"
    identity=args.state_dir/"identity.json"
    url=json.loads(identity.read_text())["url"]
    with client(url,args.ca) as http:
        while True:
            try:
                state=json.loads(identity.read_text())
                if state["url"]!=url:
                    raise SystemExit("Agent origin changed")
                poll(http,state,args.source,path)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401,403):
                    raise SystemExit("Agent authorization denied") from None
                print("Read service unavailable",flush=True)
            except httpx.TransportError:
                print("Read transport unavailable",flush=True)
            except (ValueError, OverflowError):
                print("Invalid read protocol data", flush=True)
            time.sleep(5+secrets.randbelow(1000)/1000)


if __name__=="__main__":
    main()
