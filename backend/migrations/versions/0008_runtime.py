"""保留原容器任务与租约，按类型隔离三个只读队列。"""
from alembic import op
import sqlalchemy as sa

revision = "0008_runtime"
down_revision = "0007_containers"


def upgrade():
    # 单条 MySQL 8.4 InnoDB DDL，避免先改名后加列的中间结构。
    op.execute("""ALTER TABLE container_reads
        ADD COLUMN kind ENUM('containers.list','processes.list','services.status')
            NOT NULL DEFAULT 'containers.list',
        ADD INDEX runtime_claim (agent_id,kind,state,created_at),
        RENAME TO runtime_reads""")


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM runtime_reads WHERE kind <> 'containers.list' LIMIT 1")):
        raise RuntimeError("Preserve runtime read history before rollback")
    # MySQL DDL 隐式提交。跨阶段回退必须在改表前执行旧版本的数据保护检查。
    if op.get_context().opts.get("destination_rev") != down_revision:
        if db.scalar(sa.text("SELECT 1 FROM runtime_reads LIMIT 1")):
            raise RuntimeError("Preserve container read history before rollback")
        if db.scalar(sa.text("SELECT 1 FROM users WHERE role='operator' LIMIT 1")):
            raise RuntimeError("Cannot downgrade while operator accounts exist")
        for table, condition in (
            ("log_reads","1"), ("probes","1"),
            ("hosts","archived_at IS NOT NULL OR group_name<>'' OR tags IS NOT NULL OR notes<>''"),
            ("host_grants","enabled=0"), ("audit_events","subject_id IS NOT NULL"),
            ("agent_credentials","rotation_digest IS NOT NULL OR last_used_at IS NOT NULL"),
            ("metric_snapshots","details IS NOT NULL"),
        ):
            if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")):
                raise RuntimeError("Preserve existing data before rollback")
    op.execute("""ALTER TABLE runtime_reads DROP INDEX runtime_claim,
        DROP COLUMN kind, RENAME TO container_reads""")
