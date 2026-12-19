import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .ingest import COLUMNS
from .security import db_session, fail, one, reject, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")

VISIBLE = """ FROM hosts h LEFT JOIN agents a ON a.id=h.active_agent_id
    WHERE (:admin=1 OR EXISTS (SELECT 1 FROM host_grants g
    WHERE g.host_id=h.id AND g.user_id=:uid))"""
HOSTS = """SELECT h.id,h.public_id,h.name,h.scope,h.interval_s,
    a.public_id AS agent_id,a.hostname,a.os,a.last_seen_at""" + VISIBLE


def access(user):
    return dict(admin=int(user.role == "admin"), uid=user.id)


def visible(host_id: UUID, request: Request, user=Depends(session_user), db: Session = Depends(db_session)):
    row = one(db, HOSTS+" AND h.public_id=:pid", pid=str(host_id), **access(user))
    if not row:
        reject(db, request, 404, "not_found", user.id)
    return row


def host_info(row, now):
    status = "unknown"
    if row.last_seen_at:
        status = "online" if (now-row.last_seen_at).total_seconds() <= 45 else "offline"
    return dict(id=row.public_id, name=row.name, scope=row.scope, interval_s=row.interval_s,
                agent_id=row.agent_id, hostname=row.hostname, os=row.os,
                last_seen_at=stamp(row.last_seen_at), status=status)


@router.get("/hosts")
def hosts(limit: int = Query(20, ge=1, le=100), cursor: int = Query(0, ge=0, le=2**63-1),
          db: Session = Depends(db_session), user=Depends(session_user)):
    rows = db.execute(text(HOSTS+" AND h.id>:after ORDER BY h.id LIMIT :n"),
                      dict(after=cursor, n=limit+1, **access(user))).mappings().all()
    now = utc()
    return dict(items=[host_info(r, now) for r in rows[:limit]],
                next_cursor=rows[limit-1].id if len(rows)>limit else None)


@router.get("/overview")
def overview(db: Session = Depends(db_session), user=Depends(session_user)):
    counts = one(db, """SELECT COUNT(*) AS total, COUNT(a.last_seen_at) AS known,
        COUNT(CASE WHEN a.last_seen_at>=:cutoff THEN 1 END) AS online""" + VISIBLE,
        cutoff=utc()-timedelta(seconds=45), **access(user))
    return dict(total=counts.total, online=counts.online, offline=counts.known-counts.online,
                unknown=counts.total-counts.known)


@router.get("/hosts/{host_id}")
def detail(host=Depends(visible)):
    return host_info(host, utc())


def snapshot(row, devices, now):
    age = (now-row.sampled_at).total_seconds()
    return dict(batch_id=row.batch_id, sampled_at=stamp(row.sampled_at),
                received_at=stamp(row.received_at), interval_s=row.interval_s,
                freshness="stale" if age > 3*row.interval_s else "fresh",
                metrics={k: row[k] for k in COLUMNS}, quality=json.loads(row.quality),
                devices=devices)


def device_item(row):
    return dict(kind=row.kind, device_key=row.device_key, metrics=json.loads(row.metrics),
                quality=json.loads(row.quality))


@router.get("/hosts/{host_id}/metrics/latest")
def latest(host=Depends(visible), db: Session = Depends(db_session)):
    row = one(db, """SELECT * FROM metric_snapshots WHERE host_id=:host
                    ORDER BY sampled_at DESC,id DESC LIMIT 1""", host=host.id)
    if not row:
        return {"freshness": "missing", "sampled_at": None}
    devices = db.execute(text("""SELECT * FROM metric_devices WHERE snapshot_id=:pk
                              ORDER BY id"""), {"pk": row.id}).mappings()
    return snapshot(row, [device_item(d) for d in devices], utc())


RANGE_SQL = """SELECT * FROM metric_snapshots WHERE host_id=:host
    AND sampled_at>=:start AND sampled_at<:end ORDER BY sampled_at,id LIMIT 1001"""


@router.get("/hosts/{host_id}/metrics")
def history(start: datetime | None = None, end: datetime | None = None,
            device: str | None = Query(None, min_length=1, max_length=128),
            host=Depends(visible), db: Session = Depends(db_session)):
    now = utc()
    if any(t and t.tzinfo is None for t in (start, end)):
        fail(422, "timezone_required")
    stop = end.astimezone(timezone.utc).replace(tzinfo=None) if end else now
    begin = start.astimezone(timezone.utc).replace(tzinfo=None) if start else stop-timedelta(hours=1)
    if not timedelta(0) < stop-begin <= timedelta(hours=1):
        fail(422, "range_limit")
    rows = db.execute(text(RANGE_SQL), dict(host=host.id, start=begin, end=stop)).mappings().all()
    if len(rows)>1000:
        fail(422, "point_limit")
    grouped = {r.id: [] for r in rows}
    if rows:
        devices = db.execute(text("""SELECT d.* FROM metric_devices d JOIN metric_snapshots s
            ON s.id=d.snapshot_id WHERE s.host_id=:host AND s.sampled_at>=:start AND s.sampled_at<:end
            AND (d.kind='filesystem' OR d.device_key=:device)"""),
            dict(host=host.id, start=begin, end=stop, device=device)).mappings()
        for item in devices:
            grouped[item.snapshot_id].append(device_item(item))
    return dict(start=stamp(begin), end=stamp(stop),
                items=[snapshot(r, grouped[r.id], now) for r in rows])
