"""Opt-in HTTPS lab for local tests. Never binds a non-loopback address."""
import json
import re
import sys
import secrets
import socket
import threading
import time
import uvicorn
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.admin import provision
from app.database import DB_DIR, PRIVATE, check_ready, connect_engine, verify_instance
from app.main import app
from app.security import ORIGINS, PASSWORDS, utc

CREDENTIALS = DB_DIR / "lab-admin.json"


def provision_lab():
    """Use only on the verified development database, in a single test session."""
    if not check_ready():
        raise SystemExit("M1.3 schema not ready")
    retire()
    login = "lab-" + secrets.token_hex(5)
    password = secrets.token_urlsafe(24)
    with CREDENTIALS.open("w") as stream:
        json.dump({"login": login, "password": password}, stream)
    provision(login, password)


def retire():
    """Only disable the generated lab account after verifying its local secret."""
    if not CREDENTIALS.exists():
        return
    account = json.loads(CREDENTIALS.read_text())
    if not re.fullmatch(r"lab-[a-f0-9]{10}", account["login"]):
        raise RuntimeError("Unexpected test account")
    engine = connect_engine(migration=True)
    try:
        with engine.begin() as db:
            verify_instance(db)
            row = db.execute(text("""SELECT id,password_hash,disabled_at FROM users
                WHERE login=:name AND role='admin' FOR UPDATE"""),
                dict(name=account["login"])).one_or_none()
            if not row or row.disabled_at:
                return
            PASSWORDS.verify(row.password_hash, account["password"])
            params = dict(now=utc(), uid=row.id)
            db.execute(text("UPDATE users SET disabled_at=:now WHERE id=:uid"), params)
            db.execute(text("""UPDATE sessions SET revoked_at=:now WHERE user_id=:uid
                AND revoked_at IS NULL"""), params)
            print("Disabled temporary administrator and revoked its sessions.")
    finally:
        engine.dispose()

# Launch from backend: uv run --locked python -m tests.live_lab
if __name__ == "__main__":
    if not check_ready():
        raise SystemExit("M1.3 schema not ready")
    if sys.argv[1:] == ["--retire"]:
        retire()
        sys.exit(0)
    tls = PRIVATE / "tls"
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) == 2 else 0))
    config = uvicorn.Config(app, ssl_keyfile=str(tls / "server.key"),
                            ssl_certfile=str(tls / "server.pem"), log_level="warning",
                            proxy_headers=False, limit_concurrency=24, access_log=False)
    server = uvicorn.Server(config)
    port = sock.getsockname()[1]
    ORIGINS.add(f"https://127.0.0.1:{port}")
    assets = PRIVATE.parent / "frontend/dist"
    if assets.is_dir():
        app.mount("/", StaticFiles(directory=assets, html=True))
    marker = PRIVATE / "lab-port"
    if marker.exists() and marker.read_text().strip().isdigit():
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", int(marker.read_text()))) == 0:
                raise SystemExit("A test listener is already running")
    provision_lab()
    marker.write_text(str(port))
    print("Isolated test listener on loopback", port, flush=True)

    def expire():
        deadline = time.monotonic() + 3600
        while time.monotonic() < deadline and marker.read_text() == str(port):
            time.sleep(2)
        server.should_exit = True

    threading.Thread(target=expire, daemon=True).start()
    try:
        server.run(sockets=[sock])
    finally:
        retire()
