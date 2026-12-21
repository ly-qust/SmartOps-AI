"""进程与 systemd 读取器边界。只读 Linux 对照仅使用本测试进程和固定单元。"""
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from smartops_agent import processes as proc, services as svc
from smartops_agent import runtime_reader


def point(pid=11, start=100, ticks=100, at=1, rss=1024):
    return proc.Point("sample",pid,start,"R",ticks,rss,at)


def test_pid_reuse_and_warmup():
    a = {(11,100):point(),(12,100):point(12)}
    b = {(11,101):point(start=101,ticks=1,at=2),(12,100):point(12,ticks=320,at=2)}
    rows, partial = proc.merge(a,b,1700000000,100,4096)
    assert not partial and len(rows)==3
    assert rows[0]["quality"]=="exited" and rows[0]["rss"] is None
    assert rows[1]["quality"]=="warmup" and rows[1]["cpu"] is None
    assert rows[0]["started"]!=rows[1]["started"]
    assert rows[2]["cpu"]==220 and rows[2]["memory_pct"]==25
    rows,_ = proc.merge(b,a,1700000000,100,4096)
    assert rows[-1]["quality"]=="reset"


def test_top_rss_and_cpu_are_preserved():
    first = {(i,100):point(i) for i in range(1,250)}
    second = {(i,100):point(i,ticks=100+i,at=2,rss=500-i) for i in range(1,250)}
    rows,partial = proc.merge(first,second,1700000000,100,4096)
    assert partial and len(rows)<=180
    assert {1,249} <= {r["pid"] for r in rows}


def test_proc_whitelist():
    assert proc.parse(b"11 (unlisted) S", {b"sample"},4096) is None
    if sys.platform=="linux":
        with pytest.raises(TimeoutError):
            proc.scan(["sample"],0)


@pytest.mark.skipif(sys.platform!="linux",reason="requires Linux page size")
def test_rename_is_not_exit(monkeypatch,tmp_path):
    monkeypatch.setattr(proc,"PROC",tmp_path)
    (tmp_path/"11").mkdir()
    fields = ["S"]+["0"]*21
    fields[19] = "100"
    (tmp_path/"11"/"stat").write_text("11 (other) "+" ".join(fields))
    previous = {(11,100):point()}
    assert not proc.scan(["sample"],float("inf"),previous)
    assert not previous


@pytest.mark.parametrize("params",[
    {"ids":["other.service"]},{"ids":["demo.service"],"action":"stop"},
    {"ids":["demo.service","demo.service"]},{"ids":"demo.service"},{"ids":["*"]},
])
def test_local_deny_before_command(params,monkeypatch):
    def forbidden(*args,**kwargs):
        pytest.fail("unexpected systemctl call")
    monkeypatch.setattr(subprocess,"run",forbidden)
    assert runtime_reader.read("services.status",["demo.service"],params)["status"]=="restricted"
    assert runtime_reader.read("processes.list",["worker"],{"ids":["worker"],"pid":1})["status"]=="restricted"


@pytest.mark.skipif(sys.platform != "linux",reason="requires local Linux procfs")
def test_real_process():
    pid = os.getpid()
    name = Path("/proc/self/comm").read_text().strip()
    data = proc.collect([name])
    row, = [r for r in data["items"] if r["pid"]==pid]
    assert row["rss"]>0 and row["cpu"]>=0 and row["quality"]=="valid"
    assert row["name"] == subprocess.check_output(["ps","-o","comm=","-p",str(pid)],text=True).strip()
    assert not set(row) & {"cmdline","args","environ","user"}


def test_service_failure_and_missing(monkeypatch,tmp_path):
    monkeypatch.setattr(svc,"SYSTEM",tmp_path)
    def run(args,**opts):
        assert args[:2] == ["/usr/bin/systemctl","show"]
        assert args[-3:] == ["--","demo.service","missing.service"]
        assert opts["shell"] is False and opts["timeout"]==4
        return SimpleNamespace(stdout=b"Id=demo.service\nLoadState=loaded\nActiveState=failed\nSubState=failed\n"
            b"Result=exit-code\nExecMainCode=1\nExecMainStatus=23\nExecMainExitTimestamp=@1700000000\n"
            b"StateChangeTimestamp=@1700000001\nEnvironment=hidden\n\nId=missing.service\nLoadState=not-found\n",
            stderr=b"",returncode=0)
    monkeypatch.setattr(subprocess,"run",run)
    rows = svc.collect(["demo.service","missing.service"])["items"]
    assert rows[0]["exit_status"]==23 and rows[0]["result"]=="exit-code"
    assert rows[0]["changed"]=="2023-11-14T22:13:21+00:00" and "hidden" not in str(rows)
    assert rows[1]["availability"]=="missing"
    assert svc.project("demo.service",dict(Id="other.service"))["availability"]=="unavailable"


@pytest.mark.parametrize("unit",["*","../demo.service","--help.service","a.service;id","a.timer","a\n.service"])
def test_invalid_service(unit):
    with pytest.raises(ValueError):
        svc.collect([unit])


def test_unsupported_and_denied(monkeypatch,tmp_path):
    monkeypatch.setattr(svc,"SYSTEM",tmp_path/"missing")
    assert svc.collect(["demo.service"])["status"]=="unsupported"
    monkeypatch.setattr(svc,"SYSTEM",tmp_path)
    for error,status in [(PermissionError(),"restricted"),(subprocess.TimeoutExpired("fixture",4),"unavailable")]:
        def run(*args,**kwargs):
            raise error
        monkeypatch.setattr(subprocess,"run",run)
        assert svc.collect(["demo.service"])==dict(status=status,items=[])
