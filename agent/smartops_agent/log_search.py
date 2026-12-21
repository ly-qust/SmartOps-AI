"""独立日志读取器。每次只打开本地登记的结构化副本，查询永远不能指定路径。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

import httpx

from .read_requests import poll_once

KEY = re.compile(r"[a-z][a-z0-9_-]{0,31}")
TARGETS = {"linux":KEY, "service":re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]{0,95}\.service"),
           "container":re.compile("[a-f0-9]{64}")}
LEVELS = ("debug","info","warning","error","critical")
MAX_BYTES = 1024 * 1024
MAX_LINES = 4096
# 只接经审核的投影。发现敏感字段时屏蔽整段消息，避免截短或搜索泄露秘密。
SENSITIVE = re.compile(r"password|passwd|pwd\b|secret|token|authorization|cookie|api[-_ ]?key|bearer|credential|private key|密码|密钥|口令|令牌|[?&]\w+=|@|access[-_ ]?key|session[-_ ]?id|signature|[a-z0-9_+/=-]{32,}",re.I)


def safe_message(value):
    if not isinstance(value,str) or len(value)>4096:
        raise ValueError
    if SENSITIVE.search(value) or any(not c.isprintable() for c in value):
        return "[已脱敏]"
    if len(value)>240:
        return value[:239]+"…"
    return value


def timestamp(raw):
    if not isinstance(raw,str) or len(raw)>40:
        raise ValueError
    value=datetime.fromisoformat(raw)
    if value.tzinfo is None or not 1970 <= value.year <= 9998:
        raise ValueError
    return value.astimezone(timezone.utc)


def valid_source(source,kind,target):
    return (isinstance(source,str) and KEY.fullmatch(source) and isinstance(kind,str)
            and kind in TARGETS and isinstance(target,str) and TARGETS[kind].fullmatch(target))


def snapshot(path,cursor):
    # 冻结首次打开的文件长度。后续仅重新读取该前缀末尾的有界窗口。
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or path.parent.is_symlink():
        raise PermissionError
    # Linux 副本目录须由可信账号管理。拒绝组或其他用户可改写的副本和目录。
    if sys.platform=="linux":
        parent=path.parent.lstat()
        if (parent.st_mode | before.st_mode) & 0o022 or path.parent.resolve()!=path.parent.absolute():
            raise PermissionError
    flags=os.O_RDONLY | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0) | getattr(os,"O_BINARY",0)
    with os.fdopen(os.open(path,flags),"rb") as stream:
        info=os.fstat(stream.fileno())
        end=cursor["end"] if cursor else info.st_size
        if info.st_nlink!=1 or (sys.platform=="linux" and info.st_mode & 0o022):
            raise PermissionError
        if not os.path.samestat(before,info) or info.st_size<end:
            return None
        begin=max(0,end-MAX_BYTES)
        stream.seek(begin)
        raw=stream.read(end-begin)
        if len(raw)!=end-begin or not os.path.samestat(info,path.lstat()) or path.stat().st_size<end:
            return None
        fingerprint=hashlib.sha256(f"{info.st_dev}/{info.st_ino}/{end}/".encode()+raw).hexdigest()
        if cursor and cursor["fingerprint"]!=fingerprint:
            return None
    return raw,end,fingerprint,begin


def page(path,params):
    deadline=time.monotonic()+2
    start,stop=timestamp(params["start"]),timestamp(params["stop"])
    limit,keyword,level=params["limit"],params["keyword"],params["level"]
    cursor=params["cursor"]
    if (not 0 < (stop-start).total_seconds() <= 600 or type(limit)!=int or not 1<=limit<=50
            or not isinstance(keyword,str) or len(keyword)>64 or (keyword and not keyword.isprintable())
            or level not in ("",*LEVELS) or params["order"] not in ("asc","desc")):
        raise ValueError
    if cursor is not None and (not isinstance(cursor,dict) or set(cursor)!={"end","fingerprint","index"}
            or type(cursor["end"])!=int or not 0<=cursor["end"]<2**63 or type(cursor["index"])!=int
            or not 1<=cursor["index"]<MAX_LINES or not isinstance(cursor["fingerprint"],str)
            or not re.fullmatch("[0-9a-f]{64}",cursor["fingerprint"])):
        raise ValueError
    try:
        frozen=snapshot(path,cursor)
    except FileNotFoundError:
        return failure("rotated" if cursor else "unavailable")
    if frozen is None:
        return failure("rotated")
    raw,end,fingerprint,begin=frozen
    if raw and not raw.endswith(b"\n"):
        return failure("truncated")
    if begin:
        raw=raw.partition(b"\n")[2]
        if not raw:
            return failure("truncated")
    lines=raw.rsplit(b"\n",MAX_LINES+1)[:-1]
    partial=bool(begin) or len(lines)>MAX_LINES
    hits=[]
    for position,line in enumerate(lines[-MAX_LINES:]):
        if time.monotonic()>deadline:
            return failure("timeout")
        if len(line)>16384:
            return failure("truncated")
        row=json.loads(line)
        if not isinstance(row,dict) or row.get("level") not in LEVELS:
            raise ValueError
        at=timestamp(row["at"])
        if not start<=at<stop or (level and row["level"]!=level):
            continue
        message=safe_message(row["message"])
        if keyword.casefold() in message.casefold():
            hits.append((at,position,row["level"],message))
    # 同时间戳按固定文件窗口中的行号稳定排序，重复文本也有独立位置。
    hits.sort(reverse=params["order"]=="desc")
    index=cursor["index"] if cursor else 0
    if cursor and index>=len(hits):
        return failure("rotated")
    selected=hits[index:index+limit]
    items=[dict(at=t.isoformat(),position=i,level=l,message=m) for t,i,l,m in selected]
    more=dict(end=end,fingerprint=fingerprint,index=index+limit) if index+limit<len(hits) else None
    if time.monotonic()>deadline:
        return failure("timeout")
    return dict(status="ok",items=items,cursor=more,partial=partial)


def failure(reason):
    return dict(status=reason,items=[],cursor=None,partial=False)


def read(directory,sources,params):
    try:
        if set(params)!={"source","kind","target","start","stop","level","keyword","limit","order","cursor"}:
            raise ValueError
        key,kind,target=params["source"],params["kind"],params["target"]
        if not valid_source(key,kind,target) or sources.get(key)!=(kind,target):
            return failure("restricted")
        return page(directory/(key+".jsonl"),params)
    except PermissionError:
        return failure("restricted")
    except (OSError,OverflowError):
        return failure("unavailable")
    except (ValueError,KeyError,TypeError,RecursionError):
        return failure("invalid")


def poll(http,identity,directory,sources):
    return poll_once(http,identity,"logs.search",lambda p:read(directory,sources,p),result_path="log-page")


def main():
    from .transport import client
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir",required=True,type=Path)
    parser.add_argument("--ca",required=True)
    parser.add_argument("--directory",required=True,type=Path)
    parser.add_argument("--source",action="append",required=True,help="来源ID:类型:目标，可重复")
    args=parser.parse_args()
    if sys.platform!="linux" or os.geteuid()==0:
        raise SystemExit("Non-root Linux reader required")
    sources={}
    for value in args.source:
        parts=value.split(":")
        if len(parts)!=3 or not valid_source(*parts) or parts[0] in sources:
            parser.error("Invalid log source")
        sources[parts[0]]=tuple(parts[1:])
    identity=args.state_dir/"identity.json"
    url=json.loads(identity.read_text())["url"]
    with client(url,args.ca) as http:
        while True:
            try:
                state=json.loads(identity.read_text())
                if state["url"]!=url:
                    raise SystemExit("Agent origin changed")
                poll(http,state,args.directory,sources)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401,403):
                    raise SystemExit("Agent authorization denied") from None
                print("Log request rejected",flush=True)
            except (httpx.TransportError,ValueError,OSError,OverflowError):
                print("Log reader unavailable",flush=True)
            time.sleep(5)


if __name__=="__main__":
    main()
