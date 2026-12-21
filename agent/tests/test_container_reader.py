"""模拟引擎输入，验证故障语义与字段边界。真实容器另见 isolated_containers。"""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys

import pytest

from smartops_agent import container_reader as reader

CID = "a"*64


@pytest.fixture
def exporter(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from deploy import container_export
    return container_export


def source():
    return dict(Id=CID,Name="/sample",Image="sha256:"+"b"*64,
                Config=dict(Image="mysql:8.4@sha256:"+"d"*64,Env=["hidden-marker"]),
                State=dict(Status="exited",Running=False,ExitCode=2,
                           StartedAt="2026-01-01T00:00:00Z",FinishedAt="2026-01-01T00:00:04Z"),
                NetworkSettings=dict(Ports={"80/tcp":[dict(HostPort="8020")]},Networks={"bridge":{}}),
                HostConfig=dict(Memory=1024,NanoCpus=0,CpuQuota=50000,CpuPeriod=100000),
                Mounts=[dict(Type="bind",Destination="/data",Source="/hidden-marker",RW=False)])


def test_export_projection(exporter, monkeypatch):
    monkeypatch.setattr(exporter,"fetch",lambda cid:source())
    data = exporter.collect([CID])
    assert "hidden-marker" not in json.dumps(data)
    item, = data["items"]
    assert item["image"] == "mysql:8.4" and item["exit_code"] == 2
    assert item["sample"] is None and item["cpu_limit"] == .5
    assert item["ports"] == ["8020 → 80/tcp"] and item["mounts"] == ["bind /data ro"]
    with pytest.raises(ValueError):
        exporter.collect(["../bad"])
    with pytest.raises(ValueError):
        exporter.collect([CID,CID])
    with pytest.raises(ValueError):
        exporter.project("c"*64,source())


@pytest.mark.parametrize("error,status",[(FileNotFoundError,"unavailable"),(PermissionError,"restricted"),
                                          (TimeoutError,"unavailable"),(ConnectionRefusedError,"unavailable")])
def test_missing_socket_is_not_empty(exporter,monkeypatch,error,status):
    def fail(cid):
        raise error
    monkeypatch.setattr(exporter,"fetch",fail)
    assert exporter.collect([CID])["status"] == status
    def gone(cid):
        raise exporter.ContainerMissing
    monkeypatch.setattr(exporter,"fetch",gone)
    value = exporter.collect([CID])
    assert value["status"] == "ok" and value["items"] == []


def test_cpu_and_network(exporter):
    stats = dict(read="2026-01-01T00:00:00Z",cpu_stats=dict(online_cpus=4,system_cpu_usage=12,
                 cpu_usage={"total_usage":9}),memory_stats={"usage":1024})
    assert exporter.usage(stats)["cpu"] is None and exporter.usage(stats)["rx"] is None
    stats.update(precpu_stats=dict(system_cpu_usage=4,cpu_usage={"total_usage":5}),
                 networks={"a":dict(rx_bytes=10,tx_bytes=5),"b":dict(rx_bytes=2,tx_bytes=0)})
    sample = exporter.usage(stats)
    assert sample["cpu"] == 200 and sample["rx"] == 12 and sample["tx"] == 5
    stats["cpu_stats"]["cpu_usage"]["total_usage"] = 0
    assert exporter.usage(stats)["cpu"] is None


def test_file_scope_and_freshness(tmp_path,monkeypatch,exporter):
    path = tmp_path/"containers.json"
    params = {"ids":[CID]}
    def read():
        return reader.read(tmp_path,params)["status"]
    assert read() == "unavailable"
    data = dict(items=[exporter.project(CID,source())],status="ok",ids=[CID],
                sampled_at=datetime.now(timezone.utc).isoformat())
    path.write_text(json.dumps(data))
    if sys.platform=="win32" or path.stat().st_uid != 0:
        assert read() == "restricted"
    monkeypatch.setattr(reader,"trusted",lambda *_:True)
    assert read() == "ok"
    assert reader.read(tmp_path,{"ids":["c"*64]})["status"] == "restricted"
    with pytest.raises(ValueError):
        reader.read(tmp_path,dict(params,path="/arbitrary"))
    data["items"][0]["env"] = ["hidden-marker"]
    path.write_text(json.dumps(data))
    assert read() == "restricted"
    path.write_text(json.dumps(dict(data,sampled_at=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat())))
    assert read() == "stale"
    path.write_bytes(b"x"*60001)
    assert read() == "unavailable"
