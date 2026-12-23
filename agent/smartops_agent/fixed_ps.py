"""固定 Linux 命令与目标机脱敏。绝不把用户文本、路径或可变参数传给子进程。"""
import os
import re
import selectors
import subprocess
import sys
import time
from datetime import datetime, timezone

KIND = "commands.ps.v1"
ARGV = ("/usr/bin/ps", "-ef")
COMMANDS = {KIND:ARGV, "commands.df.v1":("/usr/bin/df","-h"),
            "commands.free.v1":("/usr/bin/free","-h"), "commands.ss.v1":("/usr/bin/ss","-tuln"),
            "commands.uptime.v1":("/usr/bin/uptime",)}
LIMIT = 512 * 1024


def project(raw):
    # CMD 和 UID 均不可信。只取 procps 在 C locale 下的两个十进制标识。
    lines = raw.split(b"\n")
    if lines[0].split() != b"UID PID PPID C STIME TTY TIME CMD".split():
        raise ValueError("unexpected ps header")
    items = []
    seen = set()
    truncated = False
    for line in lines[1:]:
        if not line:
            continue
        fields = line.split(None, 7)
        if len(fields) != 8 or not all(x.isdigit() and len(x) <= 10 for x in fields[1:3]):
            truncated = True
            continue
        pid, ppid = map(int, fields[1:3])
        if not 0 < pid < 2**31 or not 0 <= ppid < 2**31 or pid in seen:
            truncated = True
            continue
        if len(items) >= 1000:
            truncated = True
            break
        seen.add(pid)
        items.append(dict(pid=pid, ppid=ppid))
    if not items:
        raise ValueError("no valid processes")
    return items, truncated


def project_system(kind, raw):
    """只提取容量、端口、时长与负载。丢弃文件系统来源、挂载路径、地址和用户。"""
    lines = raw.decode("ascii","replace").splitlines()
    size = r"[0-9]{1,6}(?:\.[0-9]{1,3})?(?:[KMGTPE]i?|B)?"
    if kind == "commands.free.v1":
        for line in lines:
            fields = line.split()
            if len(fields)==7 and fields[0]=="Mem:" and all(re.fullmatch(size,v) for v in fields[1:]):
                return [dict(total=fields[1],used=fields[2],available=fields[6])],False
    elif kind == "commands.df.v1" and lines and lines[0].startswith("Filesystem"):
        items = []
        skipped = False
        for line in lines[1:]:
            fields = line.split(None,5)
            if (len(fields)!=6 or not all(re.fullmatch(size,v) for v in fields[1:4])
                    or not re.fullmatch(r"[0-9]{1,3}%",fields[4])):
                skipped = True
                continue
            items.append(dict(root=fields[5]=="/",total=fields[1],used=fields[2],
                              available=fields[3],percent=int(fields[4][:-1])))
        if items:
            items.sort(key=lambda item:(not item["root"],-item["percent"]))
            return items[:200], skipped or len(items)>200
    elif kind=="commands.ss.v1" and lines and lines[0].startswith("Netid"):
        ports = set()
        skipped = False
        for line in lines[1:]:
            fields = line.split()
            if len(fields)>=6 and fields[0] in ("tcp","udp"):
                port = fields[4].rsplit(":",1)[-1]
                if re.fullmatch("[0-9]{1,5}",port) and 0<int(port)<=65535:
                    ports.add((fields[0],int(port)))
                    continue
            skipped = True
        if ports or not skipped:
            return [dict(protocol=p,port=n) for p,n in sorted(ports)[:500]], skipped or len(ports)>500
    elif kind=="commands.uptime.v1":
        match = re.search(r" up\s+(?:(\d+) days?,\s*)?(?:(\d+):(\d+)|(\d+) min),"
                          r".*load average: ([0-9.]+), ([0-9.]+), ([0-9.]+)\s*$",raw.decode("ascii"))
        if match:
            days,hours,minutes,short,*loads = match.groups()
            return [dict(minutes=int(days or 0)*1440+int(hours or 0)*60+int(minutes or short),
                         load1=float(loads[0]),load5=float(loads[1]),load15=float(loads[2]))],False
    raise ValueError("unexpected command output")


def collect(params, kind=KIND):
    start = datetime.now(timezone.utc).isoformat()

    def result(status, code=None, items=None, truncated=False):
        return dict(status=status, exit_code=code, items=items or [], truncated=truncated,
                    started=start, ended=datetime.now(timezone.utc).isoformat())

    if kind not in COMMANDS or params != {"operation": kind} or sys.platform != "linux" or os.geteuid() == 0:
        return result("restricted")
    deadline = time.monotonic() + 3
    try:
        proc = subprocess.Popen(COMMANDS[kind], shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, cwd="/", env={"LC_ALL":"C", "PATH":"/usr/bin"},
                              close_fds=True)
        with proc.stdout:
            try:
                raw = bytearray()
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            return result("timeout")
                        block = os.read(proc.stdout.fileno(), min(8192, LIMIT + 1 - len(raw)))
                        if not block:
                            break
                        raw.extend(block)
                        if len(raw) > LIMIT:
                            return result("limit", truncated=True)
                code = proc.wait(timeout=max(0, deadline-time.monotonic()))
                if code:
                    return result("failed", code)
                items, truncated = project(bytes(raw)) if kind==KIND else project_system(kind,bytes(raw))
                return result("ok", code, items, truncated)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    # 异常挂载上的不可中断 I/O 可能延迟退出，不能让 Popen.__exit__ 无限等待。
                    proc.wait(timeout=.25)
    except subprocess.TimeoutExpired:
        return result("timeout")
    except (OSError, ValueError):
        return result("unavailable")
