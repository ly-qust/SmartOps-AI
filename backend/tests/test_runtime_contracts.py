"""独立验证回传字段和跨实例边界，无需实际数据库。"""
import pytest
from pydantic import ValidationError

from app.runtime_contracts import ProcessResult, ServiceResult, RuntimeSources
from app.security import new_id, stamp, utc


def test_processes():
    now=stamp(utc())
    base=dict(lease_id=new_id(),observed_at=now,status="ok")
    row=dict(name="worker",pid=30,started=now,state="R",quality="valid",cpu=180,rss=1024,memory_pct=0.1)
    exited=dict(row,started="2024-01-01T00:00:00Z",state="exited",quality="exited",cpu=None,rss=None,memory_pct=None)
    assert len(ProcessResult(**base,items=[row,exited]).items)==2
    for bad in ([row,row],[dict(row,cmdline="test")],[dict(row,quality="warmup")],
                [dict(row,started=None)],[dict(row,started="2099-01-01T00:00:00Z")],
                [dict(row,cpu=-1)],[dict(row,pid=True)]):
        with pytest.raises(ValidationError):
            ProcessResult(**base,items=bad)


def test_services():
    base=dict(lease_id=new_id(),observed_at=stamp(utc()),status="ok")
    row=dict(name="demo.service",availability="missing")
    assert ServiceResult(**base,items=[row]).items[0].availability=="missing"
    for bad in ([row,row],[dict(row,active="active")],[dict(row,name="../bad.service")],
                [dict(row,environment="test")],[dict(row,availability="ok")]):
        with pytest.raises(ValidationError):
            ServiceResult(**base,items=bad)
    with pytest.raises(ValidationError):
        RuntimeSources(services=[dict(host_id=new_id(),agent_id=new_id(),readers=[1],ids=["*"])])
