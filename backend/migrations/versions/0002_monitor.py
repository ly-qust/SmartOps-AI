"""Minimal monitoring, scoped access, ingestion and archive outbox."""
from alembic import op

revision = "0002_monitor"
down_revision = "0001_archives"
branch_labels = depends_on = None

# Explicit MySQL column types and constraints. No data or credentials in migrations.
TABLES = {
    "users": """
        login VARCHAR(64) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL,
        role ENUM('admin','viewer') NOT NULL, disabled_at DATETIME(6)""",
    "sessions": """
        user_id BIGINT NOT NULL, token_digest CHAR(64) NOT NULL UNIQUE,
        created_at DATETIME(6) NOT NULL, touched_at DATETIME(6) NOT NULL,
        expires_at DATETIME(6) NOT NULL, revoked_at DATETIME(6),
        FOREIGN KEY(user_id) REFERENCES users(id), INDEX (expires_at)""",
    "hosts": """
        public_id CHAR(36) NOT NULL UNIQUE, name VARCHAR(80) NOT NULL UNIQUE,
        scope ENUM('vm','wsl2','linux','container','test') NOT NULL,
        interval_s INT NOT NULL, active_agent_id BIGINT UNIQUE,
        created_at DATETIME(6) NOT NULL""",
    "host_grants": """
        user_id BIGINT NOT NULL, host_id BIGINT NOT NULL,
        UNIQUE(user_id,host_id), FOREIGN KEY(user_id) REFERENCES users(id),
        FOREIGN KEY(host_id) REFERENCES hosts(id)""",
    "enrollments": """
        host_id BIGINT NOT NULL, secret_digest CHAR(64) NOT NULL UNIQUE,
        expires_at DATETIME(6) NOT NULL, used_at DATETIME(6),
        FOREIGN KEY(host_id) REFERENCES hosts(id)""",
    "agents": """
        public_id CHAR(36) NOT NULL UNIQUE, host_id BIGINT NOT NULL,
        hostname VARCHAR(253) NOT NULL, os VARCHAR(128) NOT NULL,
        version VARCHAR(32) NOT NULL, registered_at DATETIME(6) NOT NULL,
        last_seen_at DATETIME(6), last_heartbeat_seq BIGINT NOT NULL DEFAULT 0,
        run_id CHAR(36), revoked_at DATETIME(6),
        FOREIGN KEY(host_id) REFERENCES hosts(id), INDEX (last_seen_at)""",
    "agent_credentials": """
        agent_id BIGINT NOT NULL UNIQUE, token_digest CHAR(64) NOT NULL UNIQUE,
        expires_at DATETIME(6) NOT NULL, revoked_at DATETIME(6),
        FOREIGN KEY(agent_id) REFERENCES agents(id)""",
    "metric_snapshots": """
        host_id BIGINT NOT NULL, agent_id BIGINT NOT NULL, batch_id CHAR(36) NOT NULL,
        payload_digest CHAR(64) NOT NULL, sampled_at DATETIME(6) NOT NULL,
        received_at DATETIME(6) NOT NULL, interval_s INT NOT NULL,
        cpu_pct DOUBLE, cpu_count INT, load_1 DOUBLE, load_5 DOUBLE, load_15 DOUBLE,
        mem_total_bytes BIGINT, mem_available_bytes BIGINT, mem_pct DOUBLE,
        swap_total_bytes BIGINT, swap_used_bytes BIGINT, swap_pct DOUBLE, uptime_s DOUBLE,
        quality JSON NOT NULL, UNIQUE KEY uq_agent_batch(agent_id,batch_id),
        KEY ix_host_time(host_id,sampled_at,id), KEY ix_sampled(sampled_at,id),
        FOREIGN KEY(agent_id) REFERENCES agents(id), FOREIGN KEY(host_id) REFERENCES hosts(id)""",
    "metric_devices": """
        snapshot_id BIGINT NOT NULL, kind ENUM('network','filesystem') NOT NULL,
        device_key VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
        metrics JSON NOT NULL, quality JSON NOT NULL,
        UNIQUE(snapshot_id,kind,device_key), FOREIGN KEY(snapshot_id) REFERENCES metric_snapshots(id)""",
    "archive_queue": """
        snapshot_id BIGINT NOT NULL UNIQUE, archive_id VARCHAR(32),
        FOREIGN KEY(snapshot_id) REFERENCES metric_snapshots(id),
        FOREIGN KEY(archive_id) REFERENCES research_archives(archive_id), INDEX(archive_id,id)""",
    "audit_events": """
        request_id CHAR(36) NOT NULL, actor_type VARCHAR(16) NOT NULL, actor_id BIGINT,
        host_id BIGINT, action VARCHAR(64) NOT NULL, result VARCHAR(32) NOT NULL,
        occurred_at DATETIME(6) NOT NULL, INDEX(host_id,occurred_at,id), INDEX(actor_id,occurred_at,id)""",
}


def upgrade():
    for name, columns in TABLES.items():
        op.execute(f"CREATE TABLE {name} (id BIGINT AUTO_INCREMENT PRIMARY KEY, {columns}) "
                   "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci")
    op.create_foreign_key("fk_active_agent", "hosts", "agents", ["active_agent_id"], ["id"])


def downgrade():
    op.drop_constraint("fk_active_agent", "hosts", type_="foreignkey")
    for name in reversed(TABLES):
        op.drop_table(name)
