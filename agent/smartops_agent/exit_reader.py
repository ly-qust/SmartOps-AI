"""独立低权限进程。只转发固定目录内已过滤的容器退出事实，不依赖 Web 任务。"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import time

import httpx

from .container_reader import require_isolated, trusted
from .transport import client

ID=re.compile("[a-f0-9]{64}")


def validate(data,ids):
    if (not isinstance(data,dict) or set(data)!={"ids","sampled_ns","status","events"} or
            not isinstance(data["ids"],list) or sorted(data["ids"])!=sorted(ids) or
            type(data["sampled_ns"])!=int or not -5<=((time.time_ns()-data["sampled_ns"])/1e9)<=60 or
            data["status"] not in ("ok","partial","restricted","unavailable") or
            not isinstance(data["events"],list) or len(data["events"])>128 or
            (data["events"] and data["status"] not in ("ok","partial"))):
        raise ValueError
    for row in data["events"]:
        if not isinstance(row,dict) or set(row)!={"id","died_ns","exit_code","operation","operation_ns"}:
            raise ValueError
        died,code,op,ns=row["died_ns"],row["exit_code"],row["operation"],row["operation_ns"]
        if (row["id"] not in ids or type(died)!=int or not 0<=data["sampled_ns"]-died<=300_000_000_000
                or (code is not None and (type(code)!=int or not 0<=code<2**32))
                or op not in (None,"start","restart","kill","stop","pause","unpause")
                or (op is None)!=(ns is None) or (ns is not None and (type(ns)!=int or not 0<died-ns<=300_000_000_000))):
            raise ValueError
    return data


def read(folder,ids):
    path=folder/"exits.json"
    before=path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or folder.resolve()!=folder.absolute()
            or not trusted(folder,before)):
        raise PermissionError
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        if not os.path.samestat(before,os.fstat(f.fileno())):
            raise PermissionError
        raw=f.read(65537)
    if len(raw)>65536:
        raise ValueError
    return validate(json.loads(raw),ids)


def send(http,identity,folder,ids):
    data=read(folder,ids)
    reply=http.post("agent/container-exits",headers={"Authorization":"Bearer "+identity["token"]},json=data)
    return reply.raise_for_status().json()["inserted"]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--state-dir",type=Path,required=True)
    parser.add_argument("--ca",required=True)
    parser.add_argument("--allow",action="append",required=True)
    args=parser.parse_args()
    require_isolated()
    if not 1<=len(args.allow)<=8 or len(set(args.allow))!=len(args.allow) or not all(ID.fullmatch(i) for i in args.allow):
        parser.error("Invalid container list")
    path=args.state_dir/"identity.json"
    url=json.loads(path.read_text())["url"]
    with client(url,args.ca) as http:
        while True:
            try:
                identity=json.loads(path.read_text())
                if identity["url"]!=url:
                    raise SystemExit("Agent origin changed")
                send(http,identity,args.directory,args.allow)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401,403):
                    raise SystemExit("Exit authorization denied") from None
                print("Exit report rejected",flush=True)
            except (httpx.TransportError,OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
                print("Exit source unavailable",flush=True)
            time.sleep(10)


if __name__=="__main__":
    main()
