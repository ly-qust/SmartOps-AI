"""仅一次性库验证 0009 的保留及有损降级拒绝。"""
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text
from app import database
from app.security import new_id


def test_log_search_roundtrip(isolated_mysql):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    config=Config("alembic.ini")
    command.downgrade(config,"0008_runtime")
    insert=text("""INSERT INTO runtime_reads
        (id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline,kind)
        VALUES (:rid,1,2,3,4,:scope,'queued',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6),:kind)""")
    with isolated_mysql.begin() as db:
        for kind in ("containers.list","processes.list","services.status"):
            db.execute(insert,dict(rid=new_id(),scope="c"*64,kind=kind))
        original=db.execute(text("SELECT * FROM runtime_reads ORDER BY id")).all()
    for revision in ("head","0008_runtime","head"):
        if revision=="head":
            command.upgrade(config,revision)
        else:
            command.downgrade(config,revision)
        with isolated_mysql.connect() as db:
            assert db.execute(text("SELECT * FROM runtime_reads ORDER BY id")).all()==original
    with isolated_mysql.begin() as db:
        db.execute(insert,dict(rid=new_id(),scope="f"*64,kind="logs.search"))
    with pytest.raises(RuntimeError,match="log search history"):
        command.downgrade(config,"0008_runtime")
    assert database.check_ready()
    with isolated_mysql.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM runtime_reads"))==4
