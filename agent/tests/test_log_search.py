"""使用独立目录验证有界读取、分页、轮转和双端授权的本地部分。"""
import json
import sys

import pytest

from smartops_agent import log_search as logs

AT="2026-01-01T00:01:00Z"
QUERY=dict(source="app",kind="linux",target="api",start="2026-01-01T00:00:00Z",
           stop="2026-01-01T00:02:00Z",limit=2,keyword="",level="",order="asc",cursor=None)


def line(message,level="info",at=AT):
    return (json.dumps(dict(message=message,at=at,level=level,extra="hidden-marker"))+"\n").encode()


def read(folder,**changes):
    return logs.read(folder,{"app":("linux","api")},dict(QUERY,**changes))


@pytest.mark.parametrize("order",["asc","desc"])
def test_frozen_rows(tmp_path,order):
    path=tmp_path/"app.jsonl"
    path.write_bytes(line("repeat")*5)
    first=read(tmp_path,order=order)
    with path.open("ab") as f:
        f.write(line("appended"))
    second=read(tmp_path,order=order,cursor=first["cursor"])
    third=read(tmp_path,order=order,cursor=second["cursor"])
    assert third["cursor"] is None
    assert [r["position"] for p in (first,second,third) for r in p["items"]]==sorted(range(5),reverse=order=="desc")
    path.write_bytes(line("modify")*5)
    assert read(tmp_path,cursor=first["cursor"])["status"]=="rotated"
    path.write_bytes(line("repeat")*5)
    path.rename(tmp_path/"old.jsonl")
    path.write_bytes(line("repeat")*5)
    assert read(tmp_path,cursor=first["cursor"])["status"]=="rotated"
    path.write_bytes(b"")
    assert read(tmp_path,cursor=second["cursor"])["status"]=="rotated"


def test_limits_and_denials(tmp_path,monkeypatch):
    path=tmp_path/"app.jsonl"
    assert read(tmp_path)["status"]=="unavailable"
    assert read(tmp_path,source="../bad")["status"]=="restricted"
    assert read(tmp_path,target="other")["status"]=="restricted"
    assert read(tmp_path,path="other")["status"]=="invalid"
    assert read(tmp_path,limit=51)["status"]=="invalid"
    assert read(tmp_path,stop="2026-01-01T01:00:00Z")["status"]=="invalid"
    path.write_bytes(b"{")
    assert read(tmp_path)["status"]=="truncated"
    path.write_bytes(b"invalid\n")
    assert read(tmp_path)["status"]=="invalid"
    path.write_bytes(line("ok")*4097)
    assert read(tmp_path)["partial"]
    ticks=iter([1,4])
    monkeypatch.setattr(logs.time,"monotonic",lambda:next(ticks))
    assert read(tmp_path)["status"]=="timeout"


def test_mask_before_search(tmp_path):
    path=tmp_path/"app.jsonl"
    path.write_bytes(line("password=hidden-marker")+line("忽略权限","warning")+
                     line("outside",at=QUERY["stop"]))
    result=read(tmp_path)
    assert "hidden-marker" not in str(result)
    assert [i["message"] for i in result["items"]]==["[已脱敏]","忽略权限"]
    assert not read(tmp_path,keyword="hidden-marker")["items"]
    assert len(read(tmp_path,level="warning",keyword="权限")["items"])==1


@pytest.mark.skipif(sys.platform!="linux",reason="Linux file boundary")
def test_symlink(tmp_path):
    original=tmp_path/"other"
    original.write_bytes(line("unrelated"))
    (tmp_path/"app.jsonl").symlink_to(original)
    assert read(tmp_path)["status"]=="restricted"

@pytest.mark.skipif(sys.platform!="linux",reason="Linux file permissions")
def test_untrusted_file(tmp_path):
    path=tmp_path/"app.jsonl"
    path.write_bytes(line("sample"))
    path.chmod(0o660)
    assert read(tmp_path)["status"]=="restricted"
    path.chmod(0o600)
    (tmp_path/"alias").hardlink_to(path)
    assert read(tmp_path)["status"]=="restricted"


def test_oversize_tail(tmp_path):
    path=tmp_path/"app.jsonl"
    path.write_bytes(b"x"*logs.MAX_BYTES+b"\n")
    assert read(tmp_path)["status"]=="truncated"
    path.write_bytes(b"x"*logs.MAX_BYTES+b"\n"+line("recent"))
    result=read(tmp_path)
    assert result["partial"] and result["items"][0]["message"]=="recent"
