"""单源只读取证。数据库不保存访问日志原文。"""
from alembic import op
import sqlalchemy as sa

revision = "0006_log_reads"
down_revision = "0005_sites"


def upgrade():
    op.execute("""CREATE TABLE log_reads (
        id CHAR(36) PRIMARY KEY, user_id BIGINT NOT NULL, session_id BIGINT NOT NULL,
        agent_id BIGINT NOT NULL, check_id BIGINT NOT NULL, scope CHAR(64) NOT NULL,
        state VARCHAR(16) NOT NULL, created_at DATETIME(6) NOT NULL, deadline DATETIME(6) NOT NULL,
        lease CHAR(36), until_at DATETIME(6), claims INT NOT NULL DEFAULT 0,
        completed_at DATETIME(6), digest CHAR(64), outcome VARCHAR(24),
        matches JSON, upstream SMALLINT, matched_at DATETIME(6),
        FOREIGN KEY(check_id) REFERENCES site_checks(id),
        INDEX(agent_id,state,created_at), INDEX(check_id,scope,completed_at),
        INDEX(user_id,session_id,state)
    ) ENGINE=InnoDB""")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM log_reads LIMIT 1")):
        raise RuntimeError("Preserve read history before rollback")
    # 跨版本降级不得先删表再触发旧迁移的有损回退保护。
    if op.get_context().opts.get("destination_rev") != down_revision:
        if op.get_bind().scalar(sa.text("SELECT 1 FROM probes LIMIT 1")):
            raise RuntimeError("M2 records present, preserve them before rollback")
        if op.get_bind().scalar(sa.text("SELECT 1 FROM users WHERE role='operator' LIMIT 1")):
            raise RuntimeError("Cannot downgrade while operator accounts exist")
        for table,condition in (
            ("hosts","archived_at IS NOT NULL OR group_name<>'' OR tags IS NOT NULL OR notes<>''"),
            ("host_grants","enabled=0"),("audit_events","subject_id IS NOT NULL"),
            ("agent_credentials","rotation_digest IS NOT NULL OR last_used_at IS NOT NULL"),
            ("metric_snapshots","details IS NOT NULL"),
        ):
            if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")):
                raise RuntimeError("Cannot remove M1 asset data")
    op.drop_table("log_reads")
