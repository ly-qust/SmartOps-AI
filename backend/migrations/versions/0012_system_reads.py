"""仅在末尾追加固定操作，不改变既有枚举的序号。"""
from alembic import op
import sqlalchemy as sa

revision = "0012_system_reads"
down_revision = "0011_fixed_ps"


def upgrade():
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status','logs.search','commands.ps.v1',
             'commands.df.v1','commands.free.v1','commands.ss.v1','commands.uptime.v1')
        NOT NULL DEFAULT 'containers.list'""")


def downgrade():
    if op.get_context().opts.get("destination_rev") != down_revision:
        raise RuntimeError("Downgrade separately to 0011_fixed_ps")
    if op.get_bind().scalar(sa.text("""SELECT 1 FROM runtime_reads WHERE kind IN
            ('commands.df.v1','commands.free.v1','commands.ss.v1','commands.uptime.v1') LIMIT 1""")):
        raise RuntimeError("Preserve system command history")
    op.execute("""ALTER TABLE runtime_reads MODIFY COLUMN kind
        ENUM('containers.list','processes.list','services.status','logs.search','commands.ps.v1')
        NOT NULL DEFAULT 'containers.list'""")
