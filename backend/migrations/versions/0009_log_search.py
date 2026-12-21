"""仅追加只读日志类型。旧类型顺序、表结构与业务数据保持不变。"""
from alembic import op
import sqlalchemy as sa

revision = "0009_log_search"
down_revision = "0008_runtime"


def upgrade():
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status','logs.search')
        NOT NULL DEFAULT 'containers.list'""")


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM runtime_reads WHERE kind='logs.search' LIMIT 1")):
        raise RuntimeError("Preserve log search history before rollback")
    if op.get_context().opts.get("destination_rev") != down_revision:
        check_earlier_versions(db)
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status')
        NOT NULL DEFAULT 'containers.list'""")


def check_earlier_versions(db):
    if db.scalar(sa.text("SELECT 1 FROM runtime_reads WHERE kind <> 'containers.list' LIMIT 1")):
        raise RuntimeError("Preserve runtime read history before rollback")
    # MySQL DDL 隐式提交。跨阶段回退必须在改表前执行旧版本的数据保护检查。
    if op.get_context().opts.get("destination_rev") != "0007_containers":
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
