"""Opt-in MySQL fixture. The commit tests never use the development database."""
import io
import os
import re
import subprocess
import tarfile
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
    parser.addoption("--experience", choices=["smoke","interactive","course","rehearse"], help="isolated UI session")
    parser.addoption("--web-ps-live", action="store_true", help="本人明确启动一次第 4 次 Web 真实模型验证")
    parser.addoption("--web-ps-local", action="store_true", help="本地规则和语音可用性测试")
    parser.addoption("--isolated-mysql", action="store_true",
                     help="create a disposable local MySQL 8.4 container for committed tests")
    parser.addoption("--mysql-faults", action="store_true",
                     help="interrupt only the disposable --isolated-mysql container and its sessions")


def pytest_configure(config):
    if config.getoption("--experience") and (not config.getoption("--isolated-mysql") or
            any(config.getoption(k) for k in ("--web-ps-live","--web-ps-local","--mysql-faults"))):
        raise pytest.UsageError("Experience requires a dedicated isolated MySQL session")
    if config.getoption("--web-ps-local") and config.getoption("--web-ps-live"):
        raise pytest.UsageError("conflicting web modes")
    if config.getoption("--mysql-faults") and not config.getoption("--isolated-mysql"):
        raise pytest.UsageError("--mysql-faults requires --isolated-mysql")


def docker_error(message):
    # 保留 Docker 多行错误；本夹具不会将凭证写入 argv、环境变量或日志。
    message = re.sub(r"(?i)\b[a-f0-9]{64}\b", "<redacted>", message)
    message = re.sub(r"(?i)(password|token|api[_-]?key|authorization)(\s*[:=]\s*)[^\r\n]+",
                     r"\1\2<redacted>", message)
    return message.strip() or "(empty stderr)"


def docker_hint(message):
    lower = message.lower()
    if "tmpfs" in lower:
        return "检查 Linux tmpfs 选项、大小与内存限制"
    if any(word in lower for word in ("port is already", "ports are not available", "bind host port", "address already")):
        return "检查回环端口分配和 Windows 保留端口范围"
    if "mount" in lower or "not a directory" in lower:
        return "检查挂载目标类型和路径权限"
    if "no such image" in lower or "not found locally" in lower:
        return "核对 compose.yaml 中完整 MySQL 摘要是否已缓存"
    if "pipe" in lower or "daemon is running" in lower:
        return "检查 Docker Desktop Linux 引擎和本机上下文"
    return "按下方 Docker 错误定位，勿仅凭退出码判断"


def docker(*args, sql=None, archive=None):
    """二进制传输。避免 Windows 默认代码页或换行转换破坏诊断和 tar 内容。"""
    stage = "传入临时初始化文件" if archive is not None else args[0]
    data = sql.encode("utf-8") if sql is not None else archive
    try:
        result = subprocess.run(["docker", *args], input=data, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.fail(f"Docker {stage} 未完成 ({type(exc).__name__})，请检查本地 CLI 和引擎", pytrace=False)
    if result.returncode:
        # SQL 客户端可能回显语句，禁止将 SQL 或 stdin 拼入错误。
        detail = docker_error(result.stderr.decode("utf-8","replace"))
        if sql is not None:
            detail = "SQL 执行失败，已隐藏可能包含语句的输出"
        pytest.fail(f"Docker {stage} 退出码 {result.returncode}，{docker_hint(detail)}\nstderr:\n{detail}", pytrace=False)
    return result.stdout.decode("utf-8","replace").strip()


def bootstrap_archive(directory):
    """只打包本次新建的三个文件，不遍历目录，不携带 Windows ACL 或真实库资料。"""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream,mode="w",format=tarfile.USTAR_FORMAT) as tar:
        for name in ("root_password","migration_password","bootstrap.sql"):
            path = directory/name
            if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 16384:
                pytest.fail(f"隔离库临时文件无效：{name}", pytrace=False)
            content = path.read_bytes()
            info = tarfile.TarInfo(name)
            info.size,info.mode = len(content),0o400
            tar.addfile(info,io.BytesIO(content))
    return stream.getvalue()


# 不再向 Docker Desktop 提交 Windows bind 路径。入口只等待本次 exec 的完成标记，
# 解包、权限及文件检查全部完成后才交回镜像原生入口。超时或传输异常禁止空库启动。
WAIT_FOR_INIT = """
count=0
until [ -f /run/test-db/ready ]; do
    count=$((count+1))
    [ "$count" -lt 90 ] || exit 70
    sleep 1
done
exec /usr/local/bin/docker-entrypoint.sh mysqld "$@"
"""
LOAD_INIT = """
cd /run/test-db
umask 077
tar -xf -
chown mysql:mysql root_password migration_password bootstrap.sql
chmod 0400 root_password migration_password bootstrap.sql
chown root:mysql .
chmod 0750 .
ln -s /run/test-db/bootstrap.sql /docker-entrypoint-initdb.d/01-smartops.sql
touch ready
"""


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
    if os.getenv("DOCKER_HOST"):
        pytest.fail("DOCKER_HOST override is not allowed for isolated tests",pytrace=False)
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not endpoint.startswith(("npipe://", "unix://")):
        pytest.fail("Local Docker pipe or socket required")
    if docker("version","--format","{{.Server.Os}}") != "linux":
        pytest.fail("隔离 MySQL 需要本地 Docker Linux 引擎", pytrace=False)
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    pinned = re.search(r"image: (mysql:8\.4@sha256:[a-f0-9]{64})", compose)
    if not pinned:
        pytest.fail("Expected a pinned MySQL 8.4 image in compose.yaml")
    image = pinned.group(1)
    if docker("image","inspect","--format","{{.Os}}",image) != "linux":
        pytest.fail("本地锁定镜像不是 Linux MySQL",pytrace=False)
    print("隔离库预检通过 · 本地 Linux 引擎 · 已缓存锁定 MySQL 8.4 · 不使用宿主机挂载")
    (ROOT / ".local").mkdir(exist_ok=True)
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        patch.syspath_prepend(str(ROOT))
        from deploy import init_dev

        patch.setattr(init_dev, "PRIVATE", Path(tmp))
        # 模块导入时已绑定原私有目录。所有隔离用例均重定向静态来源路径。
        from app import containers, egress, exits, log_reads, log_search, runtime_reads
        for module in (containers, egress, exits, log_reads, log_search, runtime_reads):
            patch.setattr(module, "CONFIG", Path(tmp)/module.CONFIG.name)
        for name in ("DEBUG","PWDEBUG","NODE_OPTIONS","NODE_DEBUG","NODE_DEBUG_NATIVE","SSLKEYLOGFILE"):
            patch.delenv(name, raising=False)
        try:
            init_dev.create_database_files()
            directory = Path(tmp) / "db"
            patch.setattr(database, "DB_DIR", directory)
            archive = bootstrap_archive(directory)
        except OSError as exc:
            pytest.fail(f"隔离库临时文件读写失败，请检查工作区 .local 权限 ({type(exc).__name__})",pytrace=False)
        cid = docker(
            "run", "--pull=never", "--rm", "-d", "--label", "smartops.test=concurrency",
            "--memory=1g", "--tmpfs", "/var/lib/mysql:rw,size=512m",
            "-p", "127.0.0.1::3306",
            "--tmpfs", "/run/test-db:rw,noexec,nosuid,nodev,size=1m,mode=0700",
            "--entrypoint", "/bin/sh",
            "-e", "MYSQL_DATABASE=smartops_dev", "-e", "MYSQL_USER=smartops_migrate",
            "-e", "MYSQL_PASSWORD_FILE=/run/test-db/migration_password",
            "-e", "MYSQL_ROOT_PASSWORD_FILE=/run/test-db/root_password",
            "-e", "MYSQL_ROOT_HOST=localhost", image, "-ec", WAIT_FOR_INIT, "mysql-init",
            "--default-time-zone=+00:00", "--local-infile=OFF")
        try:
            binding = docker("port", cid, "3306/tcp")
            if not re.fullmatch(r"127\.0\.0\.1:\d+", binding):
                pytest.fail("Expected a single loopback binding")
            port = int(binding.split(":")[1])
            if not 1 <= port <= 65535 or port == database.DB_PORT:
                pytest.fail("Refusing invalid or development port")
            docker("exec","-i",cid,"/bin/sh","-ec",LOAD_INIT,archive=archive)
            del archive
            patch.setattr(database, "DB_PORT", port)
            runtime = database.app_engine()
            deadline = time.monotonic() + 60
            while True:
                try:
                    with runtime.connect() as conn:
                        database.verify_instance(conn)
                    break
                except OperationalError:
                    if time.monotonic() >= deadline or not running_test(cid):
                        pytest.fail("临时 MySQL 已退出或等待超时，请检查内存限制与回环端口",pytrace=False)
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
            print("临时 MySQL 已就绪 · 回环端口、实例标识、迁移与权限通过")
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
            if TEST_CONTAINER in request.config.stash:
                del request.config.stash[TEST_CONTAINER]
            if database.app_engine.cache_info().currsize:
                database.app_engine().dispose()
                database.app_engine.cache_clear()
            # --rm 的启动失败容器可能已经消失，不能再用 stop 的次生错误覆盖首个错误。
            if running_test(cid):
                if docker("inspect", "-f", "{{.State.Paused}}", cid) == "true":
                    docker("unpause", cid)
                docker("stop", "--time", "15", cid)


def running_test(cid):
    return docker("ps", "--no-trunc", "--filter", f"id={cid}", "--filter",
                  "label=smartops.test=concurrency", "--format", "{{.ID}}") == cid
