"""容器退出事件只追加。跨版本降级先检查旧表，防止 MySQL 隐式提交部分 DDL。"""
from alembic import op
import sqlalchemy as sa

revision = "0010_container_exits"
down_revision = "0009_log_search"


def upgrade():
    op.execute("""CREATE TABLE container_exits (
        id BIGINT PRIMARY KEY AUTO_INCREMENT,
        host_id BIGINT NOT NULL, agent_id BIGINT NOT NULL,
        container_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
        died_ns BIGINT NOT NULL, exit_code BIGINT, operation VARCHAR(16), operation_ns BIGINT,
        verdict ENUM('unexpected','planned','unknown') NOT NULL,
        plan_start DATETIME(6), plan_stop DATETIME(6), received_at DATETIME(6) NOT NULL,
        FOREIGN KEY(host_id) REFERENCES hosts(id), FOREIGN KEY(agent_id) REFERENCES agents(id),
        UNIQUE(host_id,container_id,died_ns), INDEX exit_feed(host_id,agent_id,died_ns,id)
    ) ENGINE=InnoDB""")


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM container_exits LIMIT 1")):
        raise RuntimeError("Preserve container exit history before rollback")
    target = op.get_context().opts.get("destination_rev")
    if target != down_revision:
        if db.scalar(sa.text("SELECT 1 FROM runtime_reads WHERE kind='logs.search' LIMIT 1")):
            raise RuntimeError("Preserve log search history before rollback")
        if target != "0008_runtime":
            check_earlier_versions(db)
    op.drop_table("container_exits")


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
