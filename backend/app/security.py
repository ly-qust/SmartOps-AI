import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from argon2 import PasswordHasher
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .database import app_engine, verify_instance

PASSWORDS = PasswordHasher()
COOKIE = "__Host-smartops"
ORIGINS = {"https://127.0.0.1:15173", "https://localhost:15173"}


def utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def stamp(dt):
    return dt.isoformat(timespec="microseconds") + "Z" if dt else None


def new_id():
    return str(uuid4())


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def issue():
    return secrets.token_urlsafe(32)


def fail(status, code):
    raise HTTPException(status_code=status, detail=code)


def _verified_session(options=None):
    with Session(app_engine()) as db:
        verify_instance(db.connection(execution_options=options))
        yield db


def db_session():
    yield from _verified_session()


def snapshot_session():
    # Set before the first SQL statement. The pool restores its default on return.
    # A missing FOR SHARE lookup under REPEATABLE READ can lock the index gap
    # that an unrelated agent needs for INSERT. The binding lock still serializes retries.
    yield from _verified_session({"isolation_level": "READ COMMITTED"})


def one(db, sql, **params):
    return db.execute(text(sql), params).mappings().one_or_none()


def audit(db, request, action, actor=None, host=None, result="ok", kind="user"):
    db.execute(text("""INSERT INTO audit_events
        (request_id,actor_type,actor_id,host_id,action,result,occurred_at)
        VALUES (:rid,:kind,:actor,:host,:action,:result,:ts)"""),
        dict(rid=request.state.rid, kind=kind, actor=actor, host=host, action=action,
             result=result, ts=utc()))


def reject(db, request, status, code, actor=None, kind="user"):
    audit(db, request, request.scope["route"].path, actor, result=code, kind=kind)
    db.commit()
    fail(status, code)


def csrf_token(raw):
    return hmac.digest(raw.encode(), b"csrf-v1", "sha256").hex()


def session_user(request: Request, db: Session = Depends(db_session)):
    raw = request.cookies.get(COOKIE, "")
    now = utc()
    user = one(db, """SELECT u.id,u.login,u.role,s.id AS sid,s.touched_at FROM sessions s
        JOIN users u ON u.id=s.user_id WHERE token_digest=:key AND revoked_at IS NULL
        AND disabled_at IS NULL AND expires_at>:now AND touched_at>:cutoff""",
        key=digest(raw), now=now, cutoff=now-timedelta(minutes=30))
    if not user:
        fail(401, "login_required")
    if request.method != "GET":
        if (request.headers.get("origin") not in ORIGINS or
                not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(),
                                        csrf_token(raw).encode())):
            reject(db, request, 403, "csrf", user.id)
    if now - user.touched_at > timedelta(minutes=1):
        db.execute(text("UPDATE sessions SET touched_at=:now WHERE id=:sid"),
                   {"now": now, "sid": user.sid})
        db.commit()
    return user


def admin(request: Request, db: Session = Depends(db_session), user=Depends(session_user)):
    if user.role != "admin":
        reject(db, request, 403, "forbidden", user.id)
    return user


def bearer(request, scheme):
    auth = request.headers.get("authorization", "")
    prefix = scheme + " "
    if not auth.startswith(prefix) or len(auth) != len(prefix) + 43:
        return ""
    return auth[len(prefix):]


def agent_identity(request: Request, db: Session = Depends(db_session)):
    key = digest(bearer(request, "Bearer"))
    # Match revoke's lock order. The scalar subquery only locates a candidate;
    # the outer FOR UPDATE locks the binding, not the credential in the subquery.
    binding = one(db, """SELECT id FROM agents WHERE id=(
        SELECT c.agent_id FROM agent_credentials c WHERE c.token_digest=:key
        ) AND revoked_at IS NULL FOR UPDATE""", key=key)
    if not binding:
        reject(db, request, 401, "invalid_agent", kind="agent")
    # Recheck current state after waiting, including expiry and the active host.
    # A consistent read alone could still see the pre-revocation transaction snapshot.
    agent = one(db, """SELECT a.id,a.host_id,a.last_heartbeat_seq,h.interval_s,h.scope
        FROM agents a JOIN agent_credentials c ON c.agent_id=a.id
        JOIN hosts h ON h.id=a.host_id AND h.active_agent_id=a.id
        WHERE a.id=:pk AND c.token_digest=:key AND c.revoked_at IS NULL AND c.expires_at>:now
        AND a.revoked_at IS NULL FOR UPDATE""", pk=binding.id, key=key, now=utc())
    if not agent:
        reject(db, request, 401, "invalid_agent", kind="agent")
    return agent
