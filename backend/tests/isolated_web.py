"""Explicit standalone pytest target. Disposable DB, synthetic point, loopback TLS, real Edge."""
import hashlib
import json
import os
import socket
import ssl
import subprocess
import threading
import time
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import database
from app.admin import provision
from app.main import app
from app.security import ORIGINS, issue, new_id, stamp, utc
from tests.test_snapshot_concurrency import sample


def verify_archive(engine, folder, point, monkeypatch):
    from experiments import register_archives as archive

    # The CLI imports backend.app.* from the repository root, unlike pytest's app.*.
    monkeypatch.setattr(archive, "app_engine", lambda: engine)
    monkeypatch.setattr(archive, "verify_instance", database.verify_instance)
    monkeypatch.setattr(archive, "publish", partial(archive.publish, directory=folder))
    from experiments import scheduler
    with engine.connect() as lease:
        assert lease.scalar(text("SELECT GET_LOCK(:name,0)"), dict(name=scheduler.LOCK)) == 1
        try:
            assert scheduler.run(once=True) == 2
        finally:
            lease.execute(text("SELECT RELEASE_LOCK(:name)"), dict(name=scheduler.LOCK))
    with monkeypatch.context() as patch:
        def failed(*args, **kwargs):
            raise OSError("simulated storage failure")
        patch.setattr(archive, "publish", failed)
        assert scheduler.run(once=True) == 1
        waits = []
        patch.setattr(scheduler, "time", SimpleNamespace(sleep=waits.append))
        assert scheduler.run() == 1
        assert waits == [5, 10, 20]
    with monkeypatch.context() as patch:
        def during_sleep(seconds):
            assert seconds == 60
            assert scheduler.run(once=True) == 2
            raise KeyboardInterrupt
        patch.setattr(scheduler, "time", SimpleNamespace(sleep=during_sleep))
        with pytest.raises(KeyboardInterrupt):
            scheduler.run()
    assert scheduler.run(once=True) == 0
    with engine.connect() as db:
        row = db.execute(text("SELECT archive_id,sha256 FROM research_archives")).one()
    data = (folder / row.archive_id / "disk.jsonl").read_bytes()
    assert hashlib.sha256(data).hexdigest() == row.sha256
    assert json.loads(data)["batch_id"] == point["batch_id"]


def prepare_readers(folder, host_id):
    """在一次性库给两种受限角色各授权同一台主机，第二台专用于隔离断言。"""
    engine = database.connect_engine(migration=True)
    try:
        for role in ("operator", "viewer"):
            account = {"login": role, "password": issue()}
            provision(**account, role=role)
            with engine.begin() as db:
                database.verify_instance(db)
                assert db.execute(text("""INSERT INTO host_grants(user_id,host_id)
                    SELECT u.id,h.id FROM users u CROSS JOIN hosts h
                    WHERE u.login=:role AND h.public_id=:host"""),
                    {"role": role, "host": host_id}).rowcount == 1
            (folder / f"db/lab-{role}.json").write_text(json.dumps(account))
    finally:
        engine.dispose()


def test_isolated_https(isolated_mysql, monkeypatch):
    run_web(isolated_mysql,monkeypatch)


def run_web(isolated_mysql,monkeypatch,sites=False):
    assert isolated_mysql is not None, "Requires --isolated-mysql in a separate pytest invocation"
    with isolated_mysql.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM hosts")) == 0
    from deploy.check_tls import rejection, trusted

    root = Path(__file__).resolve().parents[2]
    tls = root / ".local/tls"
    frontend = root / "frontend"
    config = uvicorn.Config(app, ssl_keyfile=str(tls / "server.key"), ssl_certfile=str(tls / "server.pem"),
                            log_level="warning", proxy_headers=False, access_log=False,
                            timeout_graceful_shutdown=5)
    server = uvicorn.Server(config)
    monkeypatch.setattr(app.router, "routes", app.router.routes.copy())
    app.mount("/", StaticFiles(directory=frontend / "dist", html=True))
    account = {"login": new_id(), "password": issue()}
    provision(**account)
    with socket.socket() as sock, TemporaryDirectory(dir=root / ".local") as tmp:
        folder = Path(tmp)
        (folder / "db").mkdir()
        (folder / "db/lab-admin.json").write_text(json.dumps(account))
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        url = f"https://127.0.0.1:{port}"
        ORIGINS.add(url)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.05)
            assert server.started
            rejection(port, ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "127.0.0.1")
            rejection(port, trusted, "wrong.invalid")
            with httpx.Client(base_url=url+"/api/v1/", verify=trusted, trust_env=False,
                              headers={"Origin": url}) as web:
                session = web.post("session", json=account)
                session.raise_for_status()
                web.headers["X-CSRF-Token"] = session.json()["csrf"]
                host = web.post("hosts", json={"name": "isolated-fixture", "scope": "vm"}).raise_for_status().json()
                ticket = web.post("hosts/"+host["id"]+"/enrollments").raise_for_status().json()
                reg = web.post("agents/register", headers={"Authorization":"Enrollment "+ticket["enrollment"]},
                               json={"hostname":"fixture", "os":"Linux", "version":"0.1.0"}).raise_for_status().json()
                with httpx.Client(base_url=url+"/api/v1/agent/", verify=trusted, trust_env=False,
                                  headers={"Authorization":"Bearer "+reg["token"]}) as agent:
                    beat = {"seq":1, "sent_at":stamp(utc()), "run_id":new_id()}
                    assert agent.post("heartbeats", json=beat).status_code == 200
                    point = sample()
                    point["metrics"]["cpu_pct"] = 21.5
                    point["quality"] = {}
                    for expected in (201, 200):
                        assert agent.post("snapshots", json=point).status_code == expected
                    verify_archive(isolated_mysql, folder / "research", point, monkeypatch)
                    web.post("hosts", json={"name":"restricted-fixture", "scope":"vm"}).raise_for_status()
                    prepare_readers(folder, host["id"])
                    env = dict(os.environ, SMARTOPS_TEST_URL=url, SMARTOPS_LAB_DIR=folder.as_posix()+"/",
                               SMARTOPS_EXPECT_BATCH=point["batch_id"], SMARTOPS_VM_PHASE="")
                    if sites:
                        from tests.isolated_sites import seed
                        seed(web,host["id"])
                        env["SMARTOPS_SITES_TEST"]="yes"
                    subprocess.run(["node", "node_modules/@playwright/test/cli.js", "test",
                                    "e2e/health.spec.ts", "e2e/monitor.spec.ts", "--workers=1",
                                    "--grep", "M2 browser" if sites else "live HTTPS|real login|isolated role",
                                    "--output", str(folder/"results")],
                                   cwd=frontend, env=env, timeout=100, check=True)
                    assert web.post("agents/"+reg["agent_id"]+"/revoke").status_code == 204
                    assert agent.post("snapshots", json=point).status_code == 401
                assert web.delete("session").status_code == 204
        finally:
            ORIGINS.discard(url)
            server.should_exit = True
            thread.join(20)
            assert not thread.is_alive()
