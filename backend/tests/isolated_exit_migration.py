"""仅独立临时库，带既有日志任务和退出事件验证回退保护。"""
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text

from app import database
from app.security import new_id
from tests.test_snapshot_concurrency import binding


def test_exit_migration(isolated_mysql):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    config=Config("alembic.ini")
    command.downgrade(config,"0009_log_search")
    with isolated_mysql.begin() as db:
        aid,hid,_=binding(db)
        db.execute(text("""INSERT INTO runtime_reads
            (id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline,kind)
            VALUES (:rid,1,2,:aid,:hid,:scope,'queued',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6),'logs.search')"""),
            dict(rid=new_id(),aid=aid,hid=hid,scope="a"*64))
        original=db.execute(text("SELECT * FROM runtime_reads")).all()
    for target in ("head","0009_log_search","head"):
        if target=="head":
            command.upgrade(config,target)
        else:
            command.downgrade(config,target)
        with isolated_mysql.connect() as db:
            assert db.execute(text("SELECT * FROM runtime_reads")).all()==original
    with isolated_mysql.begin() as db:
        db.execute(text("""INSERT INTO container_exits(host_id,agent_id,container_id,died_ns,verdict,received_at)
            VALUES (:hid,:aid,:cid,100,'unknown',UTC_TIMESTAMP(6))"""),dict(hid=hid,aid=aid,cid="a"*64))
    for target in ("0009_log_search","0007_containers"):
        with pytest.raises(RuntimeError,match="container exit history"):
            command.downgrade(config,target)
        assert database.check_ready()
        with isolated_mysql.connect() as db:
            assert db.scalar(text("SELECT COUNT(*) FROM container_exits"))==1
            assert db.execute(text("SELECT * FROM runtime_reads")).all()==original
