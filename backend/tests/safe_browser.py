"""浏览器子进程只回传约定状态，异常正文与 HTTP 调试输出不穿透到测试终端。"""
import re
import subprocess
from pathlib import Path


def checked_browser(name, *, input, timeout):
    if name not in ("commands","assistant","evidence","models"):
        raise ValueError("unknown browser")
    proc = subprocess.run(["node",f"e2e/{name}.cjs"],cwd=Path(__file__).resolve().parents[2]/"frontend",
        input=input,timeout=timeout,capture_output=True)
    if proc.returncode:
        fail = re.search(rb"Web check failed [a-z-]+\.cjs:(\d{1,5})\b",proc.stderr)
        line = int(fail[1]) if fail else "unknown"
        raise RuntimeError(f"Isolated browser failed {name}:{line}")
    for line in proc.stdout.decode("utf-8","replace").splitlines():
        if re.fullmatch(r"Edge (?:qwen|fixture|local) WSL /usr/bin/ps -ef exit=0 rows= \d{1,4}|"
                        r"WSL (?:df -h|free -h|ss -tuln|uptime) exit=0 rows= \d{1,4}|"
                        r"Host assistant scope and reset OK|"
                        r"Chinese offline speech (?:available|unavailable|unsupported|downloadable|downloading)|"
                        r"Synthetic zh-CN Windows offline recognition OK, no automatic submission",line):
            print(line,flush=True)
