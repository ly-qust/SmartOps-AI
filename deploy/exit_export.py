"""独立 Linux 导出器。只读本地引擎最近五分钟的指定容器事件，绝不复制标签或命令。"""
import argparse
import http.client
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import urlencode

from .container_export import Engine, ID

ACTIONS = ["start","kill","restart","stop","pause","unpause","die"]
SECOND = 1_000_000_000


def project(ids, end, records):
    last={}
    events=[]
    for row in sorted(records,key=lambda r:r["timeNano"]):
        cid=row["Actor"]["ID"]
        ns=row["timeNano"]
        action=row["Action"]
        if row["Type"]!="container" or cid not in ids or action not in ACTIONS or type(ns)!=int:
            raise ValueError
        if not 0<=end-ns<=300*SECOND:
            continue
        if action!="die":
            last[cid]=(ns,action)
            continue
        previous,op=last.pop(cid,(None,None))
        if previous==ns:
            previous,op=None,None
        raw=row["Actor"]["Attributes"].get("exitCode")
        code=int(raw) if isinstance(raw,str) and raw.isascii() and raw.isdecimal() and len(raw)<=10 else None
        events.append(dict(id=cid,died_ns=ns,exit_code=code if code is not None and code<2**32 else None,
                           operation=op,operation_ns=previous))
    partial=len(events)>128 or len(records)>=256
    return dict(ids=ids,sampled_ns=end,status="partial" if partial else "ok",events=events[-128:])


def collect(ids):
    if not 1<=len(ids)<=8 or len(set(ids))!=len(ids) or not all(ID.fullmatch(i) for i in ids):
        raise ValueError
    # until 取已结束的整秒。每次重叠回看，避免依赖进程内游标。
    end=int(time.time())-1
    filters={"type":["container"],"container":ids,"event":ACTIONS}
    query=urlencode(dict(since=end-300,until=end,filters=json.dumps(filters)))
    api=Engine("localhost")
    try:
        api.request("GET","/v1.45/events?"+query)
        reply=api.getresponse()
        if reply.status in (401,403):
            raise PermissionError
        if reply.status!=200:
            raise OSError
        raw=reply.read(2**20+1)
        if len(raw)>2**20:
            raise ValueError
        return project(ids,end*SECOND,[json.loads(line) for line in raw.splitlines()])
    except PermissionError:
        status="restricted"
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,http.client.HTTPException):
        status="unavailable"
    finally:
        api.close()
    return dict(ids=ids,sampled_ns=end*SECOND,status=status,events=[])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("ids",nargs="+")
    parser.add_argument("--watch",action="store_true",help="每 10 秒重复导出，可用 Ctrl+C 停止")
    args=parser.parse_args()
    while True:
        publish(args.directory,args.ids)
        if not args.watch:
            return
        time.sleep(10)


def publish(folder,ids):
    """每轮重新核对目录权限。先写同目录临时文件，再原子替换，读取者不会看到半份 JSON。"""
    info=folder.stat()
    if os.geteuid()!=0 or folder.resolve()!=folder.absolute() or info.st_uid!=0 or info.st_mode & 0o027:
        raise SystemExit("Private root directory required")
    try:
        data=json.dumps(collect(ids)).encode()
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as out:
            out.write(data)
            os.fchown(out.fileno(),0,info.st_gid)
            os.fchmod(out.fileno(),0o640)
        os.replace(out.name,folder/"exits.json")
    except (OSError,ValueError):
        raise SystemExit("Exit export failed") from None


if __name__=="__main__":
    main()
