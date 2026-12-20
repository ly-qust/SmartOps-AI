import json
from datetime import timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from .contracts import Heartbeat, Metrics, Snapshot
from .security import agent_identity, audit, db_session, digest, one, reject, snapshot_session, stamp, utc

router = APIRouter(prefix="/api/v1/agent")
COLUMNS = tuple(Metrics.model_fields)


@router.post("/heartbeats")
def heartbeat(data: Heartbeat, request: Request, db: Session = Depends(db_session),
              agent=Depends(agent_identity)):
    now = utc()
    sent = data.sent_at.astimezone(timezone.utc).replace(tzinfo=None)
    if abs((now-sent).total_seconds()) > 30:
        reject(db, request, 422, "clock_skew", agent.id, "agent")
    if data.seq <= agent.last_heartbeat_seq:
        reject(db, request, 409, "old_heartbeat", agent.id, "agent")
    # 只写状态变化，持续在线不会每 15 秒新增一行审计。
    if agent.last_seen_at is None or (now-agent.last_seen_at).total_seconds() > 45:
        action = "agent.online" if agent.last_seen_at is None else "agent.recovered"
        audit(db, request, action, agent.id, agent.host_id, kind="agent")
    db.execute(text("""UPDATE agents SET last_seen_at=:now,last_heartbeat_seq=:seq,
        run_id=:run WHERE id=:pk"""), dict(now=now, seq=data.seq, run=str(data.run_id), pk=agent.id))
    db.execute(text("UPDATE agent_credentials SET last_used_at=:now WHERE agent_id=:pk"),
               dict(now=now, pk=agent.id))
    db.commit()
    return dict(server_time=stamp(now), interval_s=agent.interval_s, config_version=1)


def snapshot_writer(request: Request, db: Session = Depends(snapshot_session)):
    # Authentication must lock the binding on the very same transaction as the insert.
    return db, agent_identity(request, db)


@router.post("/snapshots", status_code=201)
def ingest(data: Snapshot, request: Request, response: Response, writer=Depends(snapshot_writer)):
    db, agent = writer
    batch, now = str(data.batch_id), utc()
    sampled = data.sampled_at.replace(tzinfo=None)
    canonical = data.model_dump(mode="json")
    # 旧版 Agent 无扩展字段，重传时保留原规范化摘要。
    if data.details is None:
        canonical.pop("details")
    elif data.details.quality is None:
        canonical["details"].pop("quality")
    canonical["devices"].sort(key=lambda d: (d["kind"], d["device_key"]))
    fingerprint = digest(json.dumps(canonical, sort_keys=True, separators=(",", ":")))
    # agent_identity holds the binding lock until commit. The unique key is the second guard.
    old = one(db, """SELECT payload_digest,received_at FROM metric_snapshots
        WHERE agent_id=:agent AND batch_id=:batch FOR SHARE""", agent=agent.id, batch=batch)
    if old:
        if old.payload_digest != fingerprint:
            reject(db, request, 409, "batch_conflict", agent.id, "agent")
        response.status_code = 200
        return dict(batch_id=batch, received_at=stamp(old.received_at), duplicate=True)
    if not -30 <= (now-sampled).total_seconds() <= 600:
        reject(db, request, 422, "clock_skew", agent.id, "agent")
    if data.interval_s != agent.interval_s:
        reject(db, request, 422, "interval_mismatch", agent.id, "agent")
    fields = dict(host_id=agent.host_id, agent_id=agent.id, batch_id=batch,
                  sampled_at=sampled, received_at=now, interval_s=data.interval_s,
                  payload_digest=fingerprint, quality=json.dumps(data.quality),
                  details=data.details.model_dump_json() if data.details else None,
                  **data.metrics.model_dump())
    # All column names are defined by the server-side model.
    names = ",".join(fields)
    params = ",".join(":" + key for key in fields)
    pk = db.execute(text(f"INSERT INTO metric_snapshots ({names}) VALUES ({params})"), fields).lastrowid
    db.execute(text("""INSERT INTO metric_devices(snapshot_id,kind,device_key,metrics,quality)
        VALUES (:pk,:kind,:device,:metrics,:quality)"""),
        [dict(pk=pk, kind=d.kind, device=d.device_key, metrics=d.metrics.model_dump_json(),
              quality=json.dumps(d.quality)) for d in data.devices])
    if agent.scope != "test":
        db.execute(text("INSERT INTO archive_queue(snapshot_id) VALUES (:pk)"), dict(pk=pk))
    audit(db, request, "snapshot.insert", agent.id, agent.host_id, kind="agent")
    db.commit()
    return dict(batch_id=batch, received_at=stamp(now), duplicate=False)
