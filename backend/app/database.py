"""Development-only database bindings. Never fall back to the workstation DB."""
import secrets
from functools import lru_cache
from pathlib import Path

from sqlalchemy import URL, Connection, Engine, create_engine, text

PRIVATE = Path(__file__).resolve().parents[2] / ".local"
DB_DIR = PRIVATE / "db"
DB_PORT = 13306
DATABASE = "smartops_dev"
SCHEMA_HEAD = "0010_container_exits"


class WrongInstance(RuntimeError):
    pass


def connect_engine(*, migration: bool = False) -> Engine:
    role, filename = ("smartops_migrate", "migration_password") if migration else (
        "smartops_app", "app_password"
    )
    url = URL.create(
        "mysql+pymysql", username=role,
        password=(DB_DIR / filename).read_text(encoding="ascii").strip(),
        host="127.0.0.1", port=DB_PORT, database=DATABASE, query={"charset": "utf8mb4"},
    )
    # A stalled pre-ping can be followed by a stalled reconnect. Budget both
    # reads inside the Agent's 5 s read timeout on an otherwise idle pool.
    read_timeout = 3 if migration else 2
    return create_engine(
        url, pool_size=3, max_overflow=0, pool_timeout=2, pool_pre_ping=True,
        hide_parameters=True, connect_args={"connect_timeout": 2, "read_timeout": read_timeout,
                                           "write_timeout": 3},
    )


def verify_instance(connection: Connection) -> None:
    name, version, marker = connection.execute(
        text("SELECT DATABASE(), VERSION(), instance_id FROM dev_identity")
    ).one()
    expected = (DB_DIR / "instance_id").read_text(encoding="ascii").strip()
    if (name != DATABASE or not version.startswith("8.4.") or len(expected) != 64
            or not secrets.compare_digest(marker, expected)):
        raise WrongInstance("Unexpected development database. Refusing access.")


@lru_cache(maxsize=1)
def app_engine() -> Engine:
    return connect_engine()


def check_ready() -> bool:
    with app_engine().connect() as connection:
        verify_instance(connection)
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        connection.execute(text("SELECT archive_id FROM research_archives LIMIT 0"))
        connection.execute(text("SELECT batch_id, received_at FROM metric_snapshots LIMIT 0"))
        if version == SCHEMA_HEAD:
            connection.execute(text("SELECT died_ns,verdict FROM container_exits LIMIT 0"))
            connection.execute(text("SELECT kind,scope,lease,digest FROM runtime_reads LIMIT 0"))
            connection.execute(text("SELECT check_id,scope,outcome FROM log_reads LIMIT 0"))
        return version == SCHEMA_HEAD
