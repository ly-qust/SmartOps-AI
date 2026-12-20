"""M1 资产、授权与可选采集明细。历史行使用兼容默认值。"""
from alembic import op
from sqlalchemy import text

revision = "0004_assets"
down_revision = "0003_operator"
branch_labels = depends_on = None


def upgrade():
    op.execute("""ALTER TABLE hosts ADD group_name VARCHAR(64) NOT NULL DEFAULT '',
        ADD tags JSON, ADD notes VARCHAR(512) NOT NULL DEFAULT '', ADD archived_at DATETIME(6),
        ADD INDEX ix_active(archived_at,id)""")
    op.execute("ALTER TABLE host_grants ADD enabled BOOLEAN NOT NULL DEFAULT TRUE")
    op.execute("ALTER TABLE audit_events ADD subject_id BIGINT")
    op.execute("""ALTER TABLE agent_credentials ADD rotation_digest CHAR(64),
        ADD rotation_until DATETIME(6), ADD last_used_at DATETIME(6)""")
    op.execute("ALTER TABLE metric_snapshots ADD details JSON")


def downgrade():
    db = op.get_bind()
    for table, condition in (
        ("users", "role='operator'"), ("hosts", "archived_at IS NOT NULL OR group_name<>'' OR tags IS NOT NULL OR notes<>''"),
        ("host_grants", "enabled=0"), ("audit_events", "subject_id IS NOT NULL"),
        ("agent_credentials", "rotation_digest IS NOT NULL OR last_used_at IS NOT NULL"),
        ("metric_snapshots", "details IS NOT NULL"),
    ):
        if db.scalar(text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")):
            raise RuntimeError(f"Cannot downgrade with operator accounts or asset data in {table}")
    op.execute("ALTER TABLE metric_snapshots DROP details")
    op.execute("ALTER TABLE agent_credentials DROP rotation_digest, DROP rotation_until, DROP last_used_at")
    op.execute("ALTER TABLE audit_events DROP subject_id")
    op.execute("ALTER TABLE host_grants DROP enabled")
    op.execute("ALTER TABLE hosts DROP INDEX ix_active, DROP archived_at, DROP notes, DROP tags, DROP group_name")
