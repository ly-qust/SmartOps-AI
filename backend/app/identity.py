from datetime import timedelta
from uuid import UUID

from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .contracts import Host, Login, Registration
from .security import (COOKIE, ORIGINS, PASSWORDS, ROLES, admin, audit, bearer, csrf_token,
                       db_session, digest, fail, issue, new_id, one, reject, session_user,
                       stamp, utc)

router = APIRouter(prefix="/api/v1")
dummy = PASSWORDS.hash(issue())


@router.post("/session")
def login(data: Login, request: Request, response: Response, db: Session = Depends(db_session)):
    if request.headers.get("origin") not in ORIGINS:
        reject(db, request, 403, "origin")
    user = one(db, "SELECT * FROM users WHERE login=:login AND disabled_at IS NULL",
               login=data.login)
    try:
        PASSWORDS.verify(user.password_hash if user else dummy, data.password.get_secret_value())
    except VerificationError:
        reject(db, request, 401, "invalid_login")
    if not user or user.role not in ROLES:
        reject(db, request, 401, "invalid_login")
    # 耗时的密码验证不占行锁。成功后再确认身份，避免并发停用后创建旧会话。
    if not one(db, """SELECT id FROM users WHERE id=:pk AND disabled_at IS NULL
               AND role=:role AND password_hash=:pwd FOR SHARE""",
               pk=user.id, role=user.role, pwd=user.password_hash):
        reject(db, request, 401, "invalid_login")
    raw, now = issue(), utc()
    db.execute(text("""INSERT INTO sessions
        (user_id,token_digest,created_at,touched_at,expires_at)
        VALUES (:uid,:token,:now,:now,:end)"""),
        dict(uid=user.id, token=digest(raw), now=now, end=now+timedelta(hours=8)))
    audit(db, request, "login", user.id)
    db.commit()
    response.set_cookie(COOKIE, raw, max_age=28800, httponly=True, secure=True, samesite="strict")
    return dict(login=user.login, role=user.role, csrf=csrf_token(raw), sites=True)


@router.get("/session")
def current(request: Request, user=Depends(session_user)):
    return dict(login=user.login, role=user.role, csrf=csrf_token(request.cookies[COOKIE]), sites=True)


@router.delete("/session", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(db_session),
           user=Depends(session_user)):
    db.execute(text("UPDATE sessions SET revoked_at=:now WHERE id=:sid"), dict(now=utc(), sid=user.sid))
    audit(db, request, "logout", user.id)
    db.commit()
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")


@router.post("/hosts", status_code=201)
def create_host(data: Host, request: Request, db: Session = Depends(db_session), user=Depends(admin)):
    public_id = new_id()
    try:
        pk = db.execute(text("""INSERT INTO hosts (public_id,name,scope,interval_s,created_at)
            VALUES (:pid,:name,:scope,:interval_s,:now)"""),
            dict(pid=public_id, now=utc(), **data.model_dump())).lastrowid
    except IntegrityError:
        db.rollback()
        reject(db, request, 409, "name_taken", user.id)
    audit(db, request, "host.create", user.id, pk)
    db.commit()
    return dict(id=public_id, **data.model_dump())


@router.post("/hosts/{host_id}/enrollments", status_code=201)
def enrollment(host_id: UUID, request: Request, db: Session = Depends(db_session), user=Depends(admin)):
    host = one(db, "SELECT * FROM hosts WHERE public_id=:pid AND archived_at IS NULL FOR UPDATE", pid=str(host_id))
    if not host:
        reject(db, request, 404, "not_found", user.id)
    if host.active_agent_id:
        reject(db, request, 409, "already_bound", user.id)
    raw, now = issue(), utc()
    db.execute(text("UPDATE enrollments SET expires_at=:now WHERE host_id=:pk AND used_at IS NULL"),
               dict(now=now, pk=host.id))
    end = now + timedelta(minutes=10)
    db.execute(text("""INSERT INTO enrollments(host_id,secret_digest,expires_at)
                    VALUES (:host,:key,:end)"""), dict(host=host.id, key=digest(raw), end=end))
    audit(db, request, "enrollment.issue", user.id, host.id)
    db.commit()
    return dict(enrollment=raw, expires_at=stamp(end))


@router.post("/agents/register", status_code=201)
def register(data: Registration, request: Request, db: Session = Depends(db_session)):
    # Match enrollment issuance: lock the host before the ticket. The lookup
    # only identifies a candidate. Recheck the locked ticket after any wait.
    key = digest(bearer(request, "Enrollment"))
    host = one(db, """SELECT id,interval_s,scope FROM hosts WHERE id=(
        SELECT host_id FROM enrollments WHERE secret_digest=:key
        ) AND active_agent_id IS NULL AND archived_at IS NULL FOR UPDATE""", key=key)
    if not host:
        reject(db, request, 401, "invalid_enrollment", kind="agent")
    ticket = one(db, """SELECT id,expires_at FROM enrollments
        WHERE secret_digest=:key AND host_id=:host AND used_at IS NULL FOR UPDATE""",
        key=key, host=host.id)
    now = utc()
    if not ticket or ticket.expires_at <= now:
        reject(db, request, 401, "invalid_enrollment", kind="agent")
    pid, raw = new_id(), issue()
    pk = db.execute(text("""INSERT INTO agents(public_id,host_id,hostname,os,version,registered_at)
        VALUES (:pid,:host,:hostname,:os,:version,:now)"""),
        dict(pid=pid, host=host.id, now=now, **data.model_dump())).lastrowid
    db.execute(text("""INSERT INTO agent_credentials(agent_id,token_digest,expires_at)
        VALUES (:pk,:key,:end)"""), dict(pk=pk, key=digest(raw), end=now+timedelta(days=90)))
    db.execute(text("UPDATE enrollments SET used_at=:now WHERE id=:eid"), dict(now=now, eid=ticket.id))
    db.execute(text("UPDATE hosts SET active_agent_id=:pk WHERE id=:host"), dict(pk=pk, host=host.id))
    audit(db, request, "agent.bind", pk, host.id, kind="agent")
    db.commit()
    return dict(agent_id=pid, token=raw, interval_s=host.interval_s, scope=host.scope)


@router.post("/agents/{agent_id}/revoke", status_code=204)
def revoke(agent_id: UUID, request: Request, db: Session = Depends(db_session), user=Depends(admin)):
    agent = one(db, "SELECT * FROM agents WHERE public_id=:pid FOR UPDATE", pid=str(agent_id))
    if not agent:
        reject(db, request, 404, "not_found", user.id)
    args = dict(pk=agent.id, now=utc())
    db.execute(text("UPDATE agents SET revoked_at=:now WHERE id=:pk"), args)
    db.execute(text("UPDATE agent_credentials SET revoked_at=:now WHERE agent_id=:pk"), args)
    db.execute(text("UPDATE hosts SET active_agent_id=NULL WHERE active_agent_id=:pk"), args)
    audit(db, request, "agent.revoke", user.id, agent.host_id)
    db.commit()
