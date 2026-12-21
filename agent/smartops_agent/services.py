"""仅用 systemctl show 查询本地登记的规范单元，禁止转发命令、日志和自由文本。"""
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess

SYSTEM = Path("/run/systemd/system")
PROPS = ("Id","LoadState","ActiveState","SubState","Result","ExecMainCode","ExecMainStatus",
         "StateChangeTimestamp","ExecMainExitTimestamp")
UNIT = re.compile(r"[A-Za-z0-9_][a-zA-Z0-9_.@-]{0,95}\.service")


def instant(raw):
    if not raw:
        return None
    if not re.fullmatch(r"@[0-9]{1,11}",raw):
        raise ValueError
    return datetime.fromtimestamp(int(raw[1:]),timezone.utc).isoformat()


def project(name, fields):
    # 别名重定向、未知单元或属性缺失都不猜测真实状态。
    if fields.get("Id") != name:
        return dict(name=name,availability="unavailable")
    load = fields["LoadState"]
    if load == "not-found":
        return dict(name=name,availability="missing")
    if load not in ("loaded","masked"):
        return dict(name=name,availability="unavailable")
    active, sub, result = (fields.get(k) for k in ("ActiveState","SubState","Result"))
    if not active or not sub or any(v and not re.fullmatch("[a-z0-9-]{1,48}",v) for v in (active,sub,result)):
        raise ValueError
    code = int(fields.get("ExecMainCode","0"))
    return dict(name=name,availability="ok",active=active,sub=sub,result=result or None,load=load,
                changed=instant(fields.get("StateChangeTimestamp")),
                exit_at=instant(fields.get("ExecMainExitTimestamp")) if code else None,
                exit_code=code or None,exit_status=int(fields["ExecMainStatus"]) if code else None)


def collect(names):
    if not 1 <= len(names) <= 16 or not all(UNIT.fullmatch(name) for name in names):
        raise ValueError("invalid units")
    if not SYSTEM.is_dir():
        return dict(status="unsupported",items=[])
    try:
        response = subprocess.run(
            ["/usr/bin/systemctl","show","--no-pager","--no-ask-password","--timestamp=unix",
             "--property="+",".join(PROPS),"--",*names],
            capture_output=True, timeout=4, stdin=subprocess.DEVNULL, shell=False,
            env={"LC_ALL":"C","TZ":"UTC","PATH":"/usr/bin:/bin"})
        if b"Access denied" in response.stderr or b"Permission denied" in response.stderr:
            raise PermissionError
        if response.returncode or len(response.stdout)>65536 or not response.stdout.strip():
            raise ValueError
        units = {}
        for block in response.stdout.decode("ascii").strip().split("\n\n"):
            values = dict(line.split("=",1) for line in block.splitlines() if "=" in line)
            name = values.get("Id")
            if name in names:
                units[name] = project(name,values)
        items = [units.get(name,dict(name=name,availability="unavailable")) for name in names]
        return dict(status="ok",items=items)
    except FileNotFoundError:
        status = "unsupported"
    except PermissionError:
        status = "restricted"
    except (OSError,subprocess.TimeoutExpired,ValueError,KeyError,OverflowError):
        status = "unavailable"
    return dict(status=status,items=[])
