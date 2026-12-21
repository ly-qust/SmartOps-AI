"""Apply application DML grants inside the dedicated development container only."""
import subprocess

from sqlalchemy import text

from .database import PRIVATE, SCHEMA_HEAD, app_engine, verify_instance

INSERT_ONLY = ("container_exits", "audit_events", "metric_snapshots", "metric_devices", "research_archives", "probe_hosts", "alert_events")
MUTABLE = ("sessions", "hosts", "enrollments", "agents", "agent_credentials", "archive_queue", "host_grants", "users",
           "probes", "probe_grants", "site_checks", "alerts", "notification_outbox", "log_reads", "runtime_reads")


def main():
    with app_engine().connect() as db:
        verify_instance(db)
        if db.scalar(text("SELECT version_num FROM alembic_version")) != SCHEMA_HEAD:
            raise RuntimeError("Run the project migration before granting DML")
        server = db.scalar(text("SELECT @@server_uuid"))
    cmd = ["docker", "--context", "desktop-linux", "compose", "-p", "smartops-dev",
           "exec", "-T", "mysql", "sh", "-ec",
           'export MYSQL_PWD="$(cat /run/secrets/root_password)"; exec mysql -uroot -N -B smartops_dev']

    def run(sql):
        return subprocess.run(cmd, input=sql, check=True, capture_output=True,
                              text=True, cwd=PRIVATE.parent, timeout=15).stdout.strip()

    if run("SELECT @@server_uuid;") != server:
        raise RuntimeError("Unexpected container")
    for table in INSERT_ONLY + MUTABLE:
        permissions = "INSERT" if table in INSERT_ONLY else "INSERT, UPDATE"
        run(f"GRANT {permissions} ON smartops_dev.{table} TO 'smartops_app'@'%';")
    print("Verified instance. Application DML permissions applied.")


if __name__ == "__main__":
    main()
