"""Catalog for verified research manifests, independent of online snapshots."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0001_archives"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_archives",
        sa.Column("archive_id", sa.String(32), primary_key=True),
        sa.Column("source_id", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("mount", sa.String(255), nullable=False),
        sa.Column("start_at", DATETIME(fsp=6), nullable=False),
        sa.Column("end_at", DATETIME(fsp=6), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("manifest", sa.JSON, nullable=False),
        sa.CheckConstraint("end_at >= start_at", name="ck_archive_range"),
        sa.Index("ix_archive_source_time", "source_id", "start_at"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )


def downgrade():
    op.drop_table("research_archives")
