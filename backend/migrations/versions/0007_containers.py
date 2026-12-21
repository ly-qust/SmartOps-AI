"""容器查询仅持久化租约和结果摘要，不保存清单。"""
from alembic import op
import sqlalchemy as sa

revision = "0007_containers"
down_revision = "0006_log_reads"


def upgrade():
    op.execute("""CREATE TABLE container_reads (
        id CHAR(36) PRIMARY KEY, user_id BIGINT NOT NULL, session_id BIGINT NOT NULL,
        agent_id BIGINT NOT NULL, host_id BIGINT NOT NULL, scope CHAR(64) NOT NULL,
        state VARCHAR(16) NOT NULL, created_at DATETIME(6) NOT NULL, deadline DATETIME(6) NOT NULL,
        lease CHAR(36), until_at DATETIME(6), claims INT NOT NULL DEFAULT 0,
        digest CHAR(64), completed_at DATETIME(6),
        INDEX(agent_id,state,created_at), INDEX(session_id,agent_id,scope,state,deadline)
    ) ENGINE=InnoDB""")


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM container_reads LIMIT 1")):
        raise RuntimeError("Preserve container read history before rollback")
    if op.get_context().opts.get("destination_rev") != down_revision:
        if db.scalar(sa.text("SELECT 1 FROM log_reads LIMIT 1")):
            raise RuntimeError("Preserve read history before rollback")
        if db.scalar(sa.text("SELECT 1 FROM users WHERE role='operator' LIMIT 1")):
            raise RuntimeError("Cannot downgrade while operator accounts exist")
        for table, condition in (
            ("probes","1"), ("hosts","archived_at IS NOT NULL OR group_name<>'' OR tags IS NOT NULL OR notes<>''"),
            ("host_grants","enabled=0"), ("audit_events","subject_id IS NOT NULL"),
            ("agent_credentials","rotation_digest IS NOT NULL OR last_used_at IS NOT NULL"),
            ("metric_snapshots","details IS NOT NULL"),
        ):
            if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")):
                raise RuntimeError("Preserve existing data before rollback")
    op.drop_table("container_reads")
