"""空隔离库逐级回退和有历史记录时拒绝回退。"""
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text

from app import database
from app.security import new_id
from tests.test_snapshot_concurrency import binding


def test_m4_migration(isolated_mysql):
    assert isolated_mysql and database.DB_PORT != 13306
    cfg = Config("alembic.ini")
    with pytest.raises(RuntimeError, match="separately"):
        command.downgrade(cfg,"0010_container_exits")
    command.downgrade(cfg,"0011_fixed_ps")
    command.downgrade(cfg,"0010_container_exits")
    for version, kind, target in (("0011_fixed_ps","commands.ps.v1","0010_container_exits"),
                                   ("0012_system_reads","commands.free.v1","0011_fixed_ps")):
        command.upgrade(cfg,version)
        with isolated_mysql.begin() as db:
            agent,host,_ = binding(db)
            db.execute(text("""INSERT INTO runtime_reads
                (id,user_id,session_id,agent_id,host_id,scope,state,created_at,deadline,kind)
                VALUES (:rid,1,2,:agent,:host,:scope,'queued',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6),:kind)"""),
                dict(rid=new_id(),agent=agent,host=host,scope="b"*64,kind=kind))
        with pytest.raises(RuntimeError, match="Preserve"):
            command.downgrade(cfg,target)
        with isolated_mysql.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version"))==version
            assert db.scalar(text("SELECT COUNT(*) FROM runtime_reads WHERE kind=:k"),dict(k=kind))==1
    assert database.check_ready()
