"""Windows 单机验收库。仅首次显式准备可建卷，运行入口只认原容器、卷和实例。"""
import json
import msvcrt
import os
import re
import time
from contextlib import contextmanager
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy.exc import OperationalError

from app import database, grants
from deploy import init_dev
from tests.conftest import ROOT, docker, bootstrap_archive, WAIT_FOR_INIT, LOAD_INIT

HOME = ROOT/".local/m45-product"
NAME = "smartops-m45-mysql"
VOLUME = "smartops-m45-data"
LABEL = "smartops.m45.product"
START = """
if [ -d /var/lib/mysql/mysql ]; then
    unset MYSQL_PASSWORD_FILE MYSQL_ROOT_PASSWORD_FILE
    exec /usr/local/bin/docker-entrypoint.sh mysqld "$@"
fi
""" + WAIT_FOR_INIT


def require(ok):
    if not ok:
        raise RuntimeError("isolation")


def create(image):
    require(VOLUME not in docker("volume","ls","-q").splitlines())
    require(NAME not in docker("ps","-a","--format","{{.Names}}").splitlines())
    init_dev.PRIVATE = HOME
    init_dev.create_database_files()
    label = LABEL+"="+uuid4().hex
    docker("volume","create","--label",label,VOLUME)
    require(json.loads(docker("volume","inspect",VOLUME))[0]["Labels"].get(LABEL)==label.split("=")[1])
    cid = docker("run","--pull=never","-d","--name",NAME,"--label",label,
        "--memory=1g","--mount",f"type=volume,src={VOLUME},dst=/var/lib/mysql",
        "-p","127.0.0.1::3306","--tmpfs","/run/test-db:rw,noexec,nosuid,nodev,size=1m,mode=0700",
        "--entrypoint","/bin/sh","-e","MYSQL_DATABASE=smartops_dev","-e","MYSQL_USER=smartops_migrate",
        "-e","MYSQL_PASSWORD_FILE=/run/test-db/migration_password",
        "-e","MYSQL_ROOT_PASSWORD_FILE=/run/test-db/root_password",
        "-e","MYSQL_ROOT_HOST=localhost",image,"-ec",START,"mysql-init",
        "--default-time-zone=+00:00","--local-infile=OFF")
    require(re.fullmatch("[a-f0-9]{64}",cid))
    (HOME/"container").write_text(cid,encoding="ascii")


@contextmanager
def instance(prepare):
    require(not os.getenv("DOCKER_HOST") and not database.app_engine.cache_info().currsize)
    require(docker("context","inspect","--format","{{.Endpoints.docker.Host}}").startswith("npipe://"))
    image = re.search(r"image: (mysql:8\.4@sha256:[a-f0-9]{64})",(ROOT/"compose.yaml").read_text()).group(1)
    require(docker("image","inspect","--format","{{.Os}}",image)=="linux")
    require(HOME.resolve()==HOME)
    fresh = not HOME.exists()
    if fresh:
        require(prepare)
        HOME.mkdir(mode=0o700)
    with (HOME/"lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:
            raise SystemExit("实例锁不可用，请先关闭上一次启动的 Edge 验收标签页，等原终端退出。") from exc
        database.DB_DIR = HOME/"db"
        if fresh:
            create(image)
        cid = (HOME/"container").read_text(encoding="ascii")
        require(re.fullmatch("[a-f0-9]{64}",cid))
        info = json.loads(docker("container","inspect",NAME))[0]
        volume = json.loads(docker("volume","inspect",VOLUME))[0]
        require(info["Id"]==cid and info["Config"]["Image"]==image and
                volume["Labels"][LABEL]==info["Config"]["Labels"][LABEL] and
                any(m.get("Name")==VOLUME and m["Destination"]=="/var/lib/mysql" for m in info["Mounts"]))
        if not info["State"]["Running"]:
            docker("start",cid)
        binding = docker("port",cid,"3306/tcp")
        require(re.fullmatch(r"127\.0\.0\.1:\d+",binding))
        database.DB_PORT = int(binding.split(":")[1])
        require(database.DB_PORT!=13306 and database.DB_DIR.resolve()==HOME/"db")
        if fresh:
            docker("exec","-i",cid,"/bin/sh","-ec",LOAD_INIT,archive=bootstrap_archive(database.DB_DIR))
        engine = database.app_engine()
        for attempt in range(120):
            try:
                with engine.connect() as db:
                    database.verify_instance(db)
                break
            except OperationalError:
                if attempt==119:
                    raise
                time.sleep(.5)
        if fresh:
            command.upgrade(Config(str(ROOT/"backend/alembic.ini")),"head")
            sql = []
            for table in grants.INSERT_ONLY + grants.MUTABLE:
                permissions = "INSERT" if table in grants.INSERT_ONLY else "INSERT, UPDATE"
                sql.append(f"GRANT {permissions} ON smartops_dev.{table} TO 'smartops_app'@'%';")
            docker("exec","-i",cid,"sh","-ec",
                   'export MYSQL_PWD="$(cat /run/test-db/root_password)"; exec mysql -uroot -B -r',
                   sql="\n".join(sql))
            engine.dispose()
        require(database.check_ready())
        from app import containers, egress, exits, log_reads, log_search, runtime_reads
        for module in (containers,egress,exits,log_reads,log_search,runtime_reads):
            module.CONFIG = HOME/module.CONFIG.name
        print("独立持久库实例、端口、迁移版本核验通过。",flush=True)
        try:
            yield engine
        finally:
            engine.dispose()
