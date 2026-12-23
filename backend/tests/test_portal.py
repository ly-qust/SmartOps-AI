"""只在一次性 Windows MySQL 中验证本机身份引导，不访问持久验收目录。"""
import json
import sys

import pytest
from sqlalchemy import text


@pytest.mark.skipif(sys.platform!="win32",reason="Windows portal")
def test_portal_bootstrap(isolated_mysql,monkeypatch):
    if isolated_mysql is None:
        pytest.skip("requires --isolated-mysql")
    from deploy import portal
    from app import security, runtime_reads, log_reads
    directory=runtime_reads.CONFIG.parent
    assert directory==log_reads.CONFIG.parent and directory!=portal.HOME
    monkeypatch.setattr(portal,"HOME",directory)
    from tests.test_snapshot_concurrency import binding
    with isolated_mysql.begin() as conn:
        aid,hid,_=binding(conn)
        host=conn.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent=conn.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
    (directory/"session.json").write_text(json.dumps(dict(host=host,state=dict(agent_id=agent))))
    source=dict(host_id=host,agent_id=agent,readers=[999])
    runtime_reads.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
        dict(source,operation=k) for k in runtime_reads.COMMANDS if k!=runtime_reads.PS])))
    log_reads.CONFIG.write_text(json.dumps(dict(source,source="entry",probe_id=security.new_id())))
    secret=security.issue()
    monkeypatch.setattr(sys,"stdin",sys.__stdin__)
    monkeypatch.setattr(sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(portal.getpass,"getpass",lambda _:secret)
    portal.initialize()
    with pytest.raises(SystemExit,match="已存在"):
        portal.initialize()
    with isolated_mysql.connect() as conn:
        uid,digest=conn.execute(text("SELECT id,password_hash FROM users WHERE login='ops-local'")).one()
        assert security.PASSWORDS.verify(digest,secret)
        assert conn.scalar(text("SELECT COUNT(*) FROM audit_events WHERE action='portal.bootstrap' AND actor_id=:id"),dict(id=uid))==1
    from app import command_model
    from uuid import uuid4
    monkeypatch.setattr(command_model,"ACTION","test.portal.reserve")
    monkeypatch.setattr(command_model,"configure",lambda a:command_model.Provider(
        a.qwen_user,a.qwen_calls,a.qwen_fen,"fixture-only",diagnosis=a.qwen_diagnosis))
    with pytest.raises(SystemExit):
        portal.portal_model(isolated_mysql,5,True)
    with isolated_mysql.begin() as conn:
        for _ in range(3):
            conn.execute(text("""INSERT INTO audit_events(request_id,actor_type,actor_id,action,result,occurred_at)
                VALUES (:rid,'user',:uid,:action,'command',UTC_TIMESTAMP(6))"""),
                dict(rid=str(uuid4()),uid=uid,action=command_model.ACTION))
    for invalid in (3,8):
        with pytest.raises(SystemExit):
            portal.portal_model(isolated_mysql,invalid,True)
    assert not portal.portal_model(isolated_mysql,4,False).allow_transcript
    model=portal.portal_model(isolated_mysql,5,True)
    assert model.user==portal.LOGIN and model.limit==5 and model.allow_transcript and not model.diagnosis
    runtime=json.loads(runtime_reads.CONFIG.read_bytes())
    for row in runtime["ps_readers"]+runtime["command_readers"]+[json.loads(log_reads.CONFIG.read_bytes())]:
        assert row["readers"]==[999,uid]
