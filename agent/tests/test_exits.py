"""仅本地事件样本与隔离文件。"""
import json
from pathlib import Path
import sys
import time

import pytest

from smartops_agent import exit_reader

CID="a"*64


@pytest.fixture
def exporter(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from deploy import exit_export
    return exit_export


def row(ns,action="die",cid=CID):
    return dict(Type="container",Action=action,timeNano=ns,
                Actor=dict(ID=cid,Attributes=dict(exitCode="137",label="hidden-marker")))


def test_projection(exporter):
    ns=time.time_ns()
    data=exporter.project([CID],ns,[row(ns-1),row(ns-2,"kill"),row(ns),row(ns-5,"start")])
    assert "hidden-marker" not in json.dumps(data)
    assert [e["operation"] for e in data["events"]]==["kill",None]
    assert exit_reader.validate(data,[CID])==data
    with pytest.raises(ValueError):
        exporter.project([CID],ns,[row(ns,cid="b"*64)])
    with pytest.raises(ValueError):
        exporter.collect(["bad"])
    data=exporter.project([CID],ns,[row(ns-i) for i in range(140)])
    assert data["status"]=="partial" and len(data["events"])==128 and data["events"][-1]["died_ns"]==ns


@pytest.mark.parametrize("error,status",[(PermissionError,"restricted"),(TimeoutError,"unavailable")])
def test_fault(exporter,monkeypatch,error,status):
    def fail(*args):
        raise error
    monkeypatch.setattr(exporter.Engine,"request",fail)
    assert exporter.collect([CID])["status"]==status


def test_denials(exporter):
    ns=time.time_ns()
    data=exporter.project([CID],ns,[row(ns)])
    for bad in [dict(ids=["b"*64]),dict(command="x"),dict(sampled_ns=ns-70*10**9),
                dict(status="restricted"),dict(events=[dict(data["events"][0],raw="hidden-marker")])]:
        with pytest.raises(ValueError):
            exit_reader.validate(dict(data,**bad),[CID])


@pytest.mark.skipif(sys.platform!="linux",reason="Linux file boundary")
def test_links(tmp_path,monkeypatch,exporter):
    ns=time.time_ns()
    sample=exporter.project([CID],ns,[row(ns)])
    path=tmp_path/"exits.json"
    path.write_text(json.dumps(sample))
    monkeypatch.setattr(exit_reader,"trusted",lambda d,_:d==tmp_path)
    assert exit_reader.read(tmp_path,[CID])==sample
    path.rename(tmp_path/"target")
    path.symlink_to(tmp_path/"target")
    with pytest.raises(PermissionError):
        exit_reader.read(tmp_path,[CID])
