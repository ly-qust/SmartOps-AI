"""只追加独立命令类型，禁止截断已有审计记录。"""
from alembic import op
import sqlalchemy as sa

revision = "0011_fixed_ps"
down_revision = "0010_container_exits"


def upgrade():
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status','logs.search','commands.ps.v1')
        NOT NULL DEFAULT 'containers.list'""")


def downgrade():
    if op.get_context().opts.get("destination_rev") != down_revision:
        raise RuntimeError("Downgrade to 0010_container_exits separately first")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM runtime_reads WHERE kind='commands.ps.v1' LIMIT 1")):
        raise RuntimeError("Preserve command history before rollback")
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status','logs.search')
        NOT NULL DEFAULT 'containers.list'""")
