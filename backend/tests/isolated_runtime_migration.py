"""单独运行。仅在夹具创建的一次性 MySQL 上验证保留历史与拒绝有损回退。"""
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text

from app import database
from app.security import new_id


def test_roundtrip(isolated_mysql):
    assert isolated_mysql is not None and database.DB_PORT != 13306
    config = Config("alembic.ini")
    command.downgrade(config,"0007_containers")
    engine = database.connect_engine(migration=True)
    try:
        with engine.begin() as db:
            database.verify_instance(db)
            db.execute(text("""INSERT INTO container_reads
                (id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline,lease,until_at,claims,digest)
                VALUES (:rid,1,2,3,4,:scope,'running',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6)+INTERVAL 40 SECOND,
                        :lease,UTC_TIMESTAMP(6)+INTERVAL 15 SECOND,1,:digest)"""),
                dict(rid=new_id(),scope="a"*64,lease=new_id(),digest="b"*64))
            original = db.execute(text("SELECT * FROM container_reads")).mappings().one()
        command.upgrade(config,"head")
        assert database.check_ready()
        with isolated_mysql.connect() as db:
            assert db.execute(text("SELECT * FROM runtime_reads")).mappings().one()==dict(original,kind="containers.list")
        command.downgrade(config,"0007_containers")
        with engine.connect() as db:
            assert db.execute(text("SELECT * FROM container_reads")).mappings().one()==original
        command.upgrade(config,"head")
        with isolated_mysql.begin() as db:
            db.execute(text("""INSERT INTO runtime_reads
                (id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline,kind)
                VALUES (:rid,1,2,3,4,:scope,'queued',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6),'processes.list')"""),
                dict(rid=new_id(),scope="c"*64))
        with pytest.raises(RuntimeError,match="runtime read history"):
            command.downgrade(config,"0007_containers")
        assert database.check_ready()
        with isolated_mysql.connect() as db:
            assert db.scalar(text("SELECT COUNT(*) FROM runtime_reads"))==2
    finally:
        engine.dispose()
