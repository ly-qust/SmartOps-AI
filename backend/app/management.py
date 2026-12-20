"""M1 管理面。写操作只接受管理员会话，设备轮换独立验证原绑定。"""
import json
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Query
from pydantic import Field, StrictBool, SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .contracts import Contract, Interval
from .security import (admin, agent_identity, audit, db_session, digest, fail, issue, one,
                       PASSWORDS, reject, stamp, utc)

router = APIRouter(prefix="/api/v1")
DB = Annotated[Session, Depends(db_session)]
Admin = Annotated[object, Depends(admin)]
Role = Literal["admin", "operator", "viewer"]
Label = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[\w.-][\w. -]*$")]


class Account(Contract):
    login: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    password: SecretStr = Field(min_length=14, max_length=128)
    role: Role


class Change(Contract):
    role: Role
    enabled: StrictBool


class Grant(Contract):
    enabled: StrictBool


class Asset(Contract):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[\w.-][\w. -]*$")
    group_name: str = Field(max_length=64, pattern=r"^[\w. -]*$")
    tags: list[Label] = Field(max_length=16)
    notes: str = Field(max_length=512)
    interval_s: Interval


class Rotation(Contract):
    ticket: SecretStr = Field(min_length=43, max_length=43)


@router.get("/users")
def users(db: DB, user: Admin, cursor: int = Query(0, ge=0, le=2**63-1)):
    rows = db.execute(text("""SELECT id,login,role,disabled_at FROM users
        WHERE id>:cursor ORDER BY id LIMIT 101"""), {"cursor": cursor}).mappings().all()
    return dict(items=[dict(id=r.id, login=r.login, role=r.role, enabled=r.disabled_at is None,
                            current=r.id == user.id) for r in rows[:100]],
                next_cursor=rows[99].id if len(rows)>100 else None)


@router.post("/users", status_code=201)
def create_account(data: Account, request: Request, db: DB, user: Admin):
    try:
        pk = db.execute(text("INSERT INTO users(login,password_hash,role) VALUES (:login,:p,:role)"),
                        dict(login=data.login, p=PASSWORDS.hash(data.password.get_secret_value()),
                             role=data.role)).lastrowid
    except IntegrityError:
        db.rollback()
        reject(db, request, 409, "login_taken", user.id)
    audit(db, request, "user.create", user.id, result=data.role, subject=pk)
    db.commit()
    return {"id": pk}


@router.patch("/users/{uid}", status_code=204)
def change_account(uid: int, data: Change, request: Request, db: DB, user: Admin):
    # admin 依赖已按顺序锁定双方。
    if uid == user.id:
        reject(db, request, 409, "self_change", user.id)
    if not one(db, "SELECT id FROM users WHERE id=:uid FOR UPDATE", uid=uid):
        reject(db, request, 404, "not_found", user.id)
    db.execute(text("UPDATE users SET role=:role,disabled_at=:off WHERE id=:uid"),
               dict(role=data.role,off=None if data.enabled else utc(),uid=uid))
    db.execute(text("UPDATE sessions SET revoked_at=:now WHERE user_id=:uid AND revoked_at IS NULL"),
               dict(now=utc(),uid=uid))
    audit(db, request, "user.update", user.id, subject=uid,
          result=data.role+(".enabled" if data.enabled else ".disabled"))
    db.commit()


@router.get("/users/{uid}/grants")
def grants(uid: int, db: DB, user: Admin, cursor: int = Query(0, ge=0, le=2**63-1)):
    if not 0 < uid < 2**63 or not one(db, "SELECT id FROM users WHERE id=:uid", uid=uid):
        fail(404, "not_found")
    rows = db.execute(text("""SELECT h.id,h.public_id,h.name,h.archived_at,g.enabled FROM hosts h
        LEFT JOIN host_grants g ON g.host_id=h.id AND g.user_id=:uid
        WHERE h.id>:cursor ORDER BY h.id LIMIT 101"""), dict(uid=uid,cursor=cursor)).mappings().all()
    return dict(items=[dict(id=r.public_id,name=r.name,enabled=bool(r.enabled),
                            archived=bool(r.archived_at)) for r in rows[:100]],
                next_cursor=rows[99].id if len(rows)>100 else None)


@router.put("/users/{uid}/grants/{host_id}", status_code=204)
def grant(uid: int, host_id: UUID, data: Grant, request: Request, db: DB, user: Admin):
    target = one(db, "SELECT role FROM users WHERE id=:uid FOR UPDATE", uid=uid)
    host = one(db, "SELECT id FROM hosts WHERE public_id=:pid FOR UPDATE", pid=str(host_id))
    if not target or not host:
        reject(db, request, 404, "not_found", user.id)
    if target.role == "admin":
        reject(db, request, 409, "admin_scope", user.id)
    db.execute(text("""INSERT INTO host_grants(user_id,host_id,enabled) VALUES (:uid,:host,:enabled)
        ON DUPLICATE KEY UPDATE enabled=:enabled"""),dict(uid=uid,host=host.id,enabled=data.enabled))
    audit(db, request, "grant.allow" if data.enabled else "grant.withdraw", user.id, host.id, subject=uid)
    db.commit()


@router.get("/audit")
def events(db: DB, user: Admin, before: int = Query(2**63-1, gt=0, le=2**63-1)):
    rows = db.execute(text("""SELECT e.id,e.occurred_at,e.action,e.result,e.actor_type,
        u.login actor,t.login subject,h.name host FROM audit_events e
        LEFT JOIN users u ON u.id=e.actor_id AND e.actor_type='user'
        LEFT JOIN users t ON t.id=e.subject_id LEFT JOIN hosts h ON h.id=e.host_id
        WHERE e.id<:before AND e.action<>'snapshot.insert' ORDER BY e.id DESC LIMIT 51"""),
        dict(before=before)).mappings().all()
    return dict(items=[dict(r, occurred_at=stamp(r.occurred_at)) for r in rows[:50]],
                next_cursor=rows[49].id if len(rows)>50 else None)


@router.patch("/hosts/{host_id}", status_code=204)
def edit(host_id: UUID, data: Asset, request: Request, db: DB, user: Admin):
    host = one(db, "SELECT * FROM hosts WHERE public_id=:pid AND archived_at IS NULL FOR UPDATE",
               pid=str(host_id))
    if not host:
        reject(db, request, 404, "not_found", user.id)
    if host.active_agent_id and data.interval_s != host.interval_s:
        reject(db, request, 409, "rebind_for_interval", user.id)
    try:
        db.execute(text("""UPDATE hosts SET name=:name,group_name=:group_name,tags=:tags,
            notes=:notes,interval_s=:interval_s WHERE id=:pk"""),
            dict(data.model_dump(), tags=json.dumps(list(dict.fromkeys(data.tags))), pk=host.id))
    except IntegrityError:
        db.rollback()
        reject(db, request, 409, "name_taken", user.id)
    audit(db, request, "host.edit", user.id, host.id)
    db.commit()


@router.post("/hosts/{host_id}/archive", status_code=204)
def archive(host_id: UUID, request: Request, db: DB, user: Admin):
    # 和上报相同的锁顺序。若候选绑定已经变化，要求刷新再确认。
    row = one(db, "SELECT id,active_agent_id FROM hosts WHERE public_id=:pid", pid=str(host_id))
    if not row:
        reject(db, request, 404, "not_found", user.id)
    if row.active_agent_id:
        one(db, "SELECT id FROM agents WHERE id=:pk FOR UPDATE", pk=row.active_agent_id)
    host = one(db, "SELECT * FROM hosts WHERE id=:pk FOR UPDATE", pk=row.id)
    if host.active_agent_id != row.active_agent_id:
        reject(db, request, 409, "binding_changed", user.id)
    if host.archived_at:
        return
    args = dict(now=utc(),pk=row.id,agent=row.active_agent_id)
    if row.active_agent_id:
        db.execute(text("UPDATE agents SET revoked_at=:now WHERE id=:agent"), args)
        db.execute(text("UPDATE agent_credentials SET revoked_at=:now WHERE agent_id=:agent"), args)
    db.execute(text("UPDATE enrollments SET expires_at=:now WHERE host_id=:pk AND used_at IS NULL"), args)
    db.execute(text("UPDATE hosts SET active_agent_id=NULL,archived_at=:now WHERE id=:pk"), args)
    audit(db, request, "host.archive", user.id, row.id)
    db.commit()


@router.post("/agents/{agent_id}/rotation", status_code=201)
def rotation(agent_id: UUID, request: Request, db: DB, user: Admin):
    agent = one(db, "SELECT id,host_id FROM agents WHERE public_id=:pid AND revoked_at IS NULL FOR UPDATE",
                pid=str(agent_id))
    if not agent:
        reject(db, request, 404, "not_found", user.id)
    ticket, now = issue(), utc()
    until = now+timedelta(minutes=10)
    if not db.execute(text("""UPDATE agent_credentials SET rotation_digest=:key,rotation_until=:until
            WHERE agent_id=:pk AND revoked_at IS NULL AND expires_at>:now"""),
            dict(key=digest(ticket),until=until,pk=agent.id,now=now)).rowcount:
        reject(db, request, 409, "expired", user.id)
    audit(db, request, "rotation.issue", user.id, agent.host_id)
    db.commit()
    return dict(ticket=ticket,expires_at=stamp(until))


@router.post("/agent/rotate")
def rotate(data: Rotation, request: Request, db: DB, agent=Depends(agent_identity)):
    # 绑定锁由 agent_identity 持有，新密钥只在此 HTTPS 回执交给原设备一次。
    token, now = issue(), utc()
    until = now+timedelta(days=90)
    if not db.execute(text("""UPDATE agent_credentials SET token_digest=:new,expires_at=:until,
        rotation_digest=NULL,rotation_until=NULL
        WHERE agent_id=:pk AND rotation_digest=:key AND rotation_until>:now"""),
        dict(new=digest(token),until=until,pk=agent.id,key=digest(data.ticket.get_secret_value()),now=now)).rowcount:
        reject(db, request, 401, "invalid_rotation", agent.id, "agent")
    audit(db, request, "agent.rotate", agent.id, agent.host_id, kind="agent")
    db.commit()
    return {"token":token,"expires_at":stamp(until)}
