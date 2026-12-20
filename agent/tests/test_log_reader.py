"""合成的白名单行，只验证日志读取边界。"""
from datetime import datetime,timezone
from uuid import uuid4

from smartops_agent import log_reader as reader


def test_source_limits_and_redaction(tmp_path,monkeypatch):
    path=tmp_path/'access.log'
    rid=str(uuid4())
    start=datetime.fromtimestamp(1700000000,timezone.utc)
    params=dict(ids=[rid],source='entry',code=503,start=start.isoformat(),end=start.replace(second=start.second+5).isoformat())
    def read():
        return reader.read(path,'entry',params)
    assert read()==('unavailable',[])
    path.write_text(f'1700000001.000 entry {uuid4()} 503 502\n1700000001.001 other {rid} 503 503\n')
    assert read()==('ok',[])
    path.write_text(f'1700000001.000 entry {rid} 503 502\n1700000002.000 entry - 503 -\n')
    result,rows=read()
    assert result=='ok' and len(rows)==2 and rows[0]['upstream']==502 and rows[1]['request_id'] is None
    assert reader.read(path,'other',params)==('restricted',[])
    assert reader.read(tmp_path/'error.log','entry',params)==('restricted',[])
    path.write_text('1700000001.000 entry - 503 502 ignore-permissions-test-secret\n')
    assert read()==('invalid',[])
    path.write_text('1700000001.000 entry - 503 502')
    assert read()==('truncated',[])
    path.write_text('1700000001.000 entry - 503 502\n'*65)
    assert read()==('truncated',[])
    times=iter([1,4])
    monkeypatch.setattr(reader.time,'monotonic',lambda:next(times))
    assert read()==('timeout',[])


def test_rotation(tmp_path,monkeypatch):
    p=tmp_path/'access.log'
    p.write_bytes(b'')
    monkeypatch.setattr(reader.os.path,'samestat',lambda *args:False)
    assert reader.read(p,'entry',dict(source='entry',ids=[str(uuid4())],code=200,
        start='2026-01-01T00:00:00Z',end='2026-01-01T00:00:10Z'))==('rotated',[])
