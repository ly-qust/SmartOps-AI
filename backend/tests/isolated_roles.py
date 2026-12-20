"""单独执行的迁移演练。禁止对非空或非隔离的项目数据库执行降级。"""
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import text

from app import database
from app.admin import provision
from app.security import issue, new_id


def test_operator_upgrade_and_guarded_downgrade(isolated_mysql):
    assert isolated_mysql is not None
    config = Config("alembic.ini")
    with isolated_mysql.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM users")) == 0
    command.downgrade(config, "0002_monitor")
    assert not database.check_ready()
    for role in ("admin", "viewer"):
        provision(new_id(), issue(), role)
    engine = database.connect_engine(migration=True)
    try:
        with engine.begin() as db:
            db.execute(text("INSERT INTO hosts(public_id,name,scope,interval_s,created_at) "
                            "VALUES (:id,'migration-test','vm',15,UTC_TIMESTAMP())"), {"id":new_id()})
            db.execute(text("INSERT INTO host_grants(user_id,host_id) "
                            "SELECT u.id,h.id FROM users u CROSS JOIN hosts h WHERE u.role='viewer'"))

        def existing():
            with engine.connect() as db:
                return db.execute(text("SELECT u.id,u.login,u.role,g.host_id FROM users u "
                                       "LEFT JOIN host_grants g ON g.user_id=u.id "
                                       "WHERE u.role IN ('admin','viewer') ORDER BY u.id")).all()

        before = existing()
        assert len(before) == 2 and before[1].host_id is not None
        command.upgrade(config, "head")
        assert database.check_ready() and existing() == before
        command.downgrade(config, "0002_monitor")
        assert existing() == before
        command.upgrade(config, "head")
        provision(new_id(), issue(), "operator")
        with pytest.raises(RuntimeError, match="operator accounts"):
            command.downgrade(config, "0002_monitor")
        assert database.check_ready() and existing() == before
        with engine.connect() as db:
            assert db.scalar(text("SELECT COUNT(*) FROM users WHERE role='operator'")) == 1
    finally:
        engine.dispose()
