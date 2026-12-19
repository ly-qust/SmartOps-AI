"""Opt-in MySQL fixture. The commit tests never use the development database."""
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import OperationalError

from app import database, grants

ROOT = Path(__file__).resolve().parents[2]
TEST_CONTAINER = pytest.StashKey[str]()


def pytest_addoption(parser):
    parser.addoption("--isolated-mysql", action="store_true",
                     help="create a disposable local MySQL 8.4 container for committed tests")
    parser.addoption("--mysql-faults", action="store_true",
                     help="interrupt only the disposable --isolated-mysql container and its sessions")


def pytest_configure(config):
    if config.getoption("--mysql-faults") and not config.getoption("--isolated-mysql"):
        raise pytest.UsageError("--mysql-faults requires --isolated-mysql")


def docker(*args, sql=None):
    return subprocess.run(["docker", *args], input=sql, capture_output=True, text=True,
                          check=True, timeout=60).stdout.strip()


@pytest.fixture
def lock_waits(request, isolated_mysql):
    """Read only connection IDs, without granting the application monitoring privileges."""
    if isolated_mysql is None:
        pytest.skip("requires --isolated-mysql")
    cid = request.config.stash[TEST_CONTAINER]

    def read():
        output = docker("exec", "-i", cid, "sh", "-ec",
                        'export MYSQL_PWD="$(cat /run/test-db/root_password)"; exec mysql -uroot -BN',
                        sql="""SELECT w.PROCESSLIST_ID, b.PROCESSLIST_ID
                        FROM performance_schema.data_lock_waits l
                        JOIN performance_schema.threads w ON w.THREAD_ID=l.REQUESTING_THREAD_ID
                        JOIN performance_schema.threads b ON b.THREAD_ID=l.BLOCKING_THREAD_ID
                        WHERE w.PROCESSLIST_USER='smartops_app' AND b.PROCESSLIST_USER='smartops_app'""")
        return {tuple(map(int, line.split())) for line in output.splitlines()}

    return read


@pytest.fixture
def fault_db(request, isolated_mysql):
    if not request.config.getoption("--mysql-faults"):
        pytest.skip("requires explicit --isolated-mysql --mysql-faults")
    cid = request.config.stash[TEST_CONTAINER]
    if not isolated_mysql or docker("inspect", "-f", '{{index .Config.Labels "smartops.test"}}', cid) != "concurrency":
        pytest.fail("Expected the run's disposable test instance")
    return isolated_mysql, cid, docker


@pytest.fixture(scope="session")
def isolated_mysql(request):
    if not request.config.getoption("--isolated-mysql"):
        yield None
        return
    if database.app_engine.cache_info().currsize:
        pytest.fail("Refusing to reuse an open database engine")
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if os.getenv("DOCKER_HOST") or not endpoint.startswith(("npipe://", "unix://")):
        pytest.fail("Local Docker pipe or socket required")
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    pinned = re.search(r"image: (mysql:8\.4@sha256:[a-f0-9]{64})", compose)
    if not pinned:
        pytest.fail("Expected a pinned MySQL 8.4 image in compose.yaml")
    image = pinned.group(1)
    (ROOT / ".local").mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        patch.syspath_prepend(str(ROOT))
        from deploy import init_dev

        patch.setattr(init_dev, "PRIVATE", Path(tmp))
        init_dev.create_database_files()
        directory = Path(tmp) / "db"
        patch.setattr(database, "DB_DIR", directory)
        cid = docker(
            "run", "--pull=never", "--rm", "-d", "--label", "smartops.test=concurrency",
            "--memory=1g", "--tmpfs", "/var/lib/mysql:rw,size=512m",
            "-p", "127.0.0.1::3306",
            "--mount", f"type=bind,source={directory},target=/run/test-db,readonly",
            "--mount", f"type=bind,source={directory / 'bootstrap.sql'},"
                       "target=/docker-entrypoint-initdb.d/01-smartops.sql,readonly",
            "-e", "MYSQL_DATABASE=smartops_dev", "-e", "MYSQL_USER=smartops_migrate",
            "-e", "MYSQL_PASSWORD_FILE=/run/test-db/migration_password",
            "-e", "MYSQL_ROOT_PASSWORD_FILE=/run/test-db/root_password",
            "-e", "MYSQL_ROOT_HOST=localhost", image, "--default-time-zone=+00:00", "--local-infile=OFF")
        try:
            binding = docker("port", cid, "3306/tcp")
            if not re.fullmatch(r"127\.0\.0\.1:\d+", binding):
                pytest.fail("Expected a single loopback binding")
            port = int(binding.split(":")[1])
            if port == database.DB_PORT:
                pytest.fail("Refusing the development port")
            patch.setattr(database, "DB_PORT", port)
            runtime = database.app_engine()
            deadline = time.monotonic() + 60
            while True:
                try:
                    with runtime.connect() as conn:
                        database.verify_instance(conn)
                    break
                except OperationalError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
            command.upgrade(Config(str(ROOT / "backend/alembic.ini")), "head")
            sql = []
            for table in grants.INSERT_ONLY + grants.MUTABLE:
                permissions = "INSERT" if table in grants.INSERT_ONLY else "INSERT, UPDATE"
                sql.append(f"GRANT {permissions} ON smartops_dev.{table} TO 'smartops_app'@'%';")
            mysql = ("exec", "-i", cid, "sh", "-ec",
                     'export MYSQL_PWD="$(cat /run/test-db/root_password)"; exec mysql -uroot -B -r')
            docker(*mysql, sql="\n".join(sql))
            runtime.dispose()  # reopen runtime sessions with the new grants
            if not database.check_ready():
                pytest.fail("Unexpected schema")
            request.config.stash[TEST_CONTAINER] = cid
            yield runtime
            if request.session.testsfailed:
                # Never print InnoDB's SQL or row contents, only index/lock metadata.
                status = docker(*mysql, sql="SHOW ENGINE INNODB STATUS;")
                if "LATEST DETECTED DEADLOCK" in status:
                    block = status.split("LATEST DETECTED DEADLOCK", 1)[1].split("WE ROLL BACK", 1)[0]
                    print("deadlock locks:", re.findall(
                        r"index (\w+) of table .*?lock_mode ([^\n]+)", block))
        finally:
            try:
                if TEST_CONTAINER in request.config.stash:
                    del request.config.stash[TEST_CONTAINER]
                if docker("inspect", "-f", "{{.State.Paused}}", cid) == "true":
                    docker("unpause", cid)
                if database.app_engine.cache_info().currsize:
                    database.app_engine().dispose()
                    database.app_engine.cache_clear()
            finally:
                docker("stop", "--time", "15", cid)
