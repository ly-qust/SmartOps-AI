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

import httpx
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
    assert archive.drain() == (1, 1)
    assert archive.drain() == (0, 0)
    with engine.connect() as db:
        row = db.execute(text("SELECT archive_id,sha256 FROM research_archives")).one()
    data = (folder / row.archive_id / "disk.jsonl").read_bytes()
    assert hashlib.sha256(data).hexdigest() == row.sha256
    assert json.loads(data)["batch_id"] == point["batch_id"]


def test_isolated_https(isolated_mysql, monkeypatch):
    assert isolated_mysql is not None, "Requires --isolated-mysql in a separate pytest invocation"
    with isolated_mysql.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM hosts")) == 0
    from deploy.check_tls import rejection, trusted

    root = Path(__file__).resolve().parents[2]
    tls = root / ".local/tls"
    frontend = root / "frontend"
    config = uvicorn.Config(app, ssl_keyfile=str(tls / "server.key"), ssl_certfile=str(tls / "server.pem"),
                            log_level="warning", proxy_headers=False, access_log=False)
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
                    env = dict(os.environ, SMARTOPS_TEST_URL=url, SMARTOPS_LAB_DIR=folder.as_posix()+"/",
                               SMARTOPS_EXPECT_BATCH=point["batch_id"], SMARTOPS_VM_PHASE="")
                    subprocess.run(["node", "node_modules/@playwright/test/cli.js", "test",
                                    "e2e/health.spec.ts", "e2e/monitor.spec.ts", "--workers=1",
                                    "--grep", "live HTTPS|real login", "--output", str(folder/"results")],
                                   cwd=frontend, env=env, timeout=100, check=True)
                    assert web.post("agents/"+reg["agent_id"]+"/revoke").status_code == 204
                    assert agent.post("snapshots", json=point).status_code == 401
                assert web.delete("session").status_code == 204
        finally:
            ORIGINS.discard(url)
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()
