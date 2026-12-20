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
ROLES = ("admin", "viewer", "operator")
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


def audit(db, request, action, actor=None, host=None, result="ok", kind="user", subject=None):
    db.execute(text("""INSERT INTO audit_events
        (request_id,actor_type,actor_id,host_id,action,result,occurred_at,subject_id)
        VALUES (:rid,:kind,:actor,:host,:action,:result,:ts,:subject)"""),
        dict(rid=request.state.rid, kind=kind, actor=actor, host=host, action=action,
             result=result, ts=utc(), subject=subject))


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
    # 每次按当前账号读取角色，旧会话不保留旧权限。未知角色不能继承授权。
    if not user or user.role not in ROLES:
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
    if request.method != "GET":
        # 认证和写入之间可能发生撤权。按账号主键顺序锁定双方，再锁会话，
        # 直至业务提交。两名管理员互相降权时后取得锁的一方必须重新判定。
        raw = str(request.path_params.get("uid", user.id))
        if not raw.isascii() or not raw.isdecimal() or len(raw)>19 or not 0<int(raw)<2**63:
            reject(db, request, 422, "invalid_user", user.id)
        actors = {r.id:r for r in db.execute(text("""SELECT id,role,disabled_at FROM users
            WHERE id IN (:actor,:target) ORDER BY id FOR UPDATE"""),
            dict(actor=user.id,target=int(raw))).mappings()}
        actor = actors.get(user.id)
        if not actor or actor.disabled_at or actor.role != "admin":
            reject(db, request, 403, "forbidden", user.id)
        now = utc()
        if not one(db, """SELECT id FROM sessions WHERE id=:sid AND revoked_at IS NULL
                AND expires_at>:now AND touched_at>:cutoff FOR UPDATE""",
                sid=user.sid, now=now, cutoff=now-timedelta(minutes=30)):
            fail(401, "login_required")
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
    agent = one(db, """SELECT a.id,a.host_id,a.last_heartbeat_seq,a.last_seen_at,h.interval_s,h.scope
        FROM agents a JOIN agent_credentials c ON c.agent_id=a.id
        JOIN hosts h ON h.id=a.host_id AND h.active_agent_id=a.id AND h.archived_at IS NULL
        WHERE a.id=:pk AND c.token_digest=:key AND c.revoked_at IS NULL AND c.expires_at>:now
        AND a.revoked_at IS NULL FOR UPDATE""", pk=binding.id, key=key, now=utc())
    if not agent:
        reject(db, request, 401, "invalid_agent", kind="agent")
    return agent
