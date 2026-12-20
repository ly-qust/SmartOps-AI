"""网站计划、独立读权与动作、计划时隙和故障转换。"""
from alembic import op
from sqlalchemy import text

revision = "0005_sites"
down_revision = "0004_assets"
branch_labels = depends_on = None

TABLES = {
    "probes": """
        public_id CHAR(36) NOT NULL UNIQUE, name VARCHAR(80) NOT NULL UNIQUE,
        endpoint VARCHAR(64) NOT NULL, location VARCHAR(32) NOT NULL, policy CHAR(64) NOT NULL,
        route VARCHAR(64), audience CHAR(64), rule_json JSON NOT NULL,
        version BIGINT NOT NULL DEFAULT 1, enabled BOOLEAN NOT NULL DEFAULT TRUE, next_at DATETIME(6) NOT NULL,
        state VARCHAR(20) NOT NULL DEFAULT 'unknown', streak INT NOT NULL DEFAULT 0,
        since_at DATETIME(6), last_at DATETIME(6), active_id BIGINT,
        UNIQUE(endpoint,location), INDEX(enabled,next_at)""",
    "probe_hosts": """
        probe_id BIGINT NOT NULL, host_id BIGINT NOT NULL, UNIQUE(probe_id,host_id),
        FOREIGN KEY(probe_id) REFERENCES probes(id), FOREIGN KEY(host_id) REFERENCES hosts(id)""",
    "probe_grants": """
        probe_id BIGINT NOT NULL, user_id BIGINT NOT NULL, rights JSON NOT NULL,
        FOREIGN KEY(probe_id) REFERENCES probes(id), FOREIGN KEY(user_id) REFERENCES users(id),
        UNIQUE(probe_id,user_id)""",
    "site_checks": """
        probe_id BIGINT NOT NULL, location VARCHAR(32) NOT NULL, scheduled_at DATETIME(6) NOT NULL,
        rule_version BIGINT NOT NULL, period_s INT NOT NULL, deadline DATETIME(6) NOT NULL, received_at DATETIME(6), decision VARCHAR(20) NOT NULL,
        reason VARCHAR(32), attempts JSON, final_request_id CHAR(36), upstream_status SMALLINT,
        late VARCHAR(12), gap_count INT NOT NULL DEFAULT 1, FOREIGN KEY(probe_id) REFERENCES probes(id),
        UNIQUE(probe_id,location,scheduled_at), INDEX(probe_id,scheduled_at,id)""",
    "alerts": """
        probe_id BIGINT NOT NULL, rule_version BIGINT NOT NULL, level VARCHAR(12) NOT NULL,
        first_at DATETIME(6) NOT NULL, fired_at DATETIME(6) NOT NULL, good_at DATETIME(6),
        recovered_at DATETIME(6), handling VARCHAR(12) NOT NULL DEFAULT 'open',
        active_probe BIGINT GENERATED ALWAYS AS (IF(recovered_at IS NULL,probe_id,NULL)) STORED UNIQUE,
        FOREIGN KEY(probe_id) REFERENCES probes(id), INDEX(probe_id,fired_at,id)""",
    "alert_events": """
        alert_id BIGINT NOT NULL, action VARCHAR(16) NOT NULL, occurred_at DATETIME(6) NOT NULL,
        user_id BIGINT, note VARCHAR(512), FOREIGN KEY(alert_id) REFERENCES alerts(id),
        FOREIGN KEY(user_id) REFERENCES users(id), INDEX(alert_id,id)""",
    "notification_outbox": """
        alert_id BIGINT NOT NULL, transition_name VARCHAR(16) NOT NULL, route VARCHAR(64) NOT NULL,
        audience CHAR(64) NOT NULL, state VARCHAR(16) NOT NULL DEFAULT 'pending',
        attempts INT NOT NULL DEFAULT 0, due_at DATETIME(6) NOT NULL, reason VARCHAR(40),
        FOREIGN KEY(alert_id) REFERENCES alerts(id), UNIQUE(alert_id,transition_name,route,audience),
        INDEX(state,due_at)"""
}


def upgrade():
    for name, columns in TABLES.items():
        op.execute(f"CREATE TABLE {name} (id BIGINT AUTO_INCREMENT PRIMARY KEY, {columns}) "
                   "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci")


def downgrade():
    db = op.get_bind()
    if db.scalar(text("SELECT 1 FROM probes LIMIT 1")):
        raise RuntimeError("M2 records present, preserve them before rollback")
    # MySQL DDL 分步提交。跨过 0004 时先拦截已知的下游拒绝，避免拆掉新表才失败。
    if op.get_context().opts.get("destination_rev") != down_revision:
        if db.scalar(text("SELECT 1 FROM users WHERE role='operator' LIMIT 1")):
            raise RuntimeError("Cannot downgrade while operator accounts exist")
        for table,condition in (
            ("hosts","archived_at IS NOT NULL OR group_name<>'' OR tags IS NOT NULL OR notes<>''"),
            ("host_grants","enabled=0"),("audit_events","subject_id IS NOT NULL"),
            ("agent_credentials","rotation_digest IS NOT NULL OR last_used_at IS NOT NULL"),
            ("metric_snapshots","details IS NOT NULL"),
        ):
            if db.scalar(text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")):
                raise RuntimeError("Cannot remove M1 asset data")
    for table in reversed(TABLES):
        op.drop_table(table)
