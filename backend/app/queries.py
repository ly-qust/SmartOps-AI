import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .ingest import COLUMNS
from .security import db_session, fail, one, reject, session_user, stamp, utc

router = APIRouter(prefix="/api/v1")

# 先按权限限定主机，再统计、分页或按公开 ID 取详情。指标端点复用 visible。
# 一条 host_grants 只代表读权，运维人员不能借此签发或撤销设备身份。
VISIBLE = """ FROM hosts h LEFT JOIN agents a ON a.id=h.active_agent_id
    LEFT JOIN agent_credentials c ON c.agent_id=a.id
    WHERE (:admin=1 OR EXISTS (SELECT 1 FROM host_grants g
    WHERE g.host_id=h.id AND g.user_id=:uid AND g.enabled=1))"""
HOSTS = """SELECT h.id,h.active_agent_id,h.public_id,h.name,h.scope,h.interval_s,
    h.group_name,h.tags,h.notes,h.archived_at,c.expires_at,c.last_used_at,c.rotation_until,
    a.public_id AS agent_id,a.hostname,a.os,a.last_seen_at""" + VISIBLE


def access(user):
    """身份来自 session_user，客户端不能指定查询用户或管理员标记。"""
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
                group_name=row.group_name,tags=json.loads(row.tags or "[]"),notes=row.notes,
                archived_at=stamp(row.archived_at),expires_at=stamp(row.expires_at),
                last_used_at=stamp(row.last_used_at),rotation_until=stamp(row.rotation_until),
                last_seen_at=stamp(row.last_seen_at), status=status)


@router.get("/hosts")
def hosts(archived: bool = False, limit: int = Query(20, ge=1, le=100), cursor: int = Query(0, ge=0, le=2**63-1),
          db: Session = Depends(db_session), user=Depends(session_user)):
    scope = " IS NOT NULL" if archived else " IS NULL"
    rows = db.execute(text(HOSTS+" AND h.archived_at"+scope+" AND h.id>:after ORDER BY h.id LIMIT :n"),
                      dict(after=cursor, n=limit+1, **access(user))).mappings().all()
    now = utc()
    return dict(items=[host_info(r, now) for r in rows[:limit]],
                next_cursor=rows[limit-1].id if len(rows)>limit else None)


@router.get("/overview")
def overview(db: Session = Depends(db_session), user=Depends(session_user)):
    counts = one(db, """SELECT COUNT(*) AS total, COUNT(a.last_seen_at) AS known,
        COUNT(CASE WHEN a.last_seen_at>=:cutoff THEN 1 END) AS online""" + VISIBLE+" AND h.archived_at IS NULL",
        cutoff=utc()-timedelta(seconds=45), **access(user))
    return dict(total=counts.total, online=counts.online, offline=counts.known-counts.online,
                unknown=counts.total-counts.known)


@router.get("/hosts/{host_id}")
def detail(host=Depends(visible)):
    return host_info(host, utc())


def snapshot(row, devices, now, include_details=False):
    age = (now-row.sampled_at).total_seconds()
    return dict(batch_id=row.batch_id, sampled_at=stamp(row.sampled_at),
                received_at=stamp(row.received_at), interval_s=row.interval_s,
                freshness="stale" if age > 3*row.interval_s else "fresh",
                metrics={k: row[k] for k in COLUMNS}, quality=json.loads(row.quality),
                details=json.loads(row.details) if include_details and row.details else None,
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
    return dict(snapshot(row, [device_item(d) for d in devices], utc(), True),
                current_binding=row.agent_id == host.active_agent_id)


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
    items = []
    previous = None
    for row in rows:
        item = snapshot(row,grouped[row.id],now)
        disk = next((d["metrics"] for d in item["devices"] if d["kind"]=="filesystem"),{})
        current = (row.agent_id,disk.get("filesystem_id"),disk.get("fs_total_bytes"))
        changes = []
        if previous:
            for key,old,value in zip(("binding","filesystem","capacity"),previous,current):
                if old is not None and value is not None and old!=value:
                    changes.append(key)
        item["changes"] = changes
        previous = current
        items.append(item)
    interfaces = db.execute(text("""SELECT DISTINCT d.device_key FROM metric_snapshots s
        JOIN metric_devices d ON d.snapshot_id=s.id WHERE s.host_id=:host AND s.sampled_at>=:start
        AND s.sampled_at<:end AND d.kind='network' AND d.device_key<>'unavailable'
        ORDER BY d.device_key LIMIT 512"""),dict(host=host.id,start=begin,end=stop)).scalars().all() if rows else []
    return dict(start=stamp(begin), end=stamp(stop), items=items,interfaces=interfaces)

@router.get("/resources")
def resources(db: Session = Depends(db_session), user=Depends(session_user)):
    """固定 15 分钟窗口。每分钟每台只采用最后一帧，避免高频主机权重过大。"""
    now = utc()
    start = now.replace(second=0,microsecond=0)-timedelta(minutes=14)
    scope = HOSTS+" AND h.archived_at IS NULL"
    rows = db.execute(text(f"""WITH allowed AS ({scope}),
        ordered AS (SELECT s.id,s.host_id,h.public_id,h.name,h.scope,s.sampled_at,s.interval_s,
            s.cpu_pct,s.mem_available_bytes,s.mem_total_bytes,
            ROW_NUMBER() OVER (PARTITION BY s.host_id,TIMESTAMPDIFF(MINUTE,:start,s.sampled_at)
                ORDER BY s.sampled_at DESC,s.id DESC) rn
            FROM allowed h JOIN metric_snapshots s ON s.host_id=h.id AND s.agent_id=h.active_agent_id
            WHERE s.sampled_at>=:start AND s.sampled_at<=:now)
        SELECT o.*,d.kind,d.device_key,d.metrics FROM ordered o
        JOIN metric_devices d ON d.snapshot_id=o.id
        WHERE o.rn=1 ORDER BY o.sampled_at,o.id LIMIT 30001"""),
        dict(start=start,now=now,**access(user))).mappings().all()
    if len(rows)>30000:
        fail(422,"point_limit")
    buckets = [{} for _ in range(15)]
    latest = {}
    for r in rows:
        group = buckets[int((r.sampled_at-start).total_seconds()//60)]
        if r.host_id not in group:
            group[r.host_id] = dict(row=r,net=[])
        item = group[r.host_id]
        latest[r.host_id] = item
        data = json.loads(r.metrics)
        if r.kind == "filesystem":
            item["fs"] = data
        elif not r.device_key.startswith(("lo","br-","docker","veth","virbr","tun","tap")):
            item["net"].append(data)

    def ratio(used, total):
        return used/total*100 if total else None

    series = []
    for i,group in enumerate(buckets):
        cpu, net = [], []
        mem = total = used = capacity = 0
        for item in group.values():
            r = item["row"]
            if r.cpu_pct is not None:
                cpu.append(r.cpu_pct)
            if r.mem_total_bytes and r.mem_available_bytes is not None:
                total += r.mem_total_bytes
                mem += r.mem_total_bytes-r.mem_available_bytes
            fs = item.get("fs",{})
            if fs.get("fs_used_bytes") is not None and fs.get("fs_free_bytes") is not None:
                used += fs["fs_used_bytes"]
                capacity += fs["fs_used_bytes"]+fs["fs_free_bytes"]
            # 无法判定多接口拓扑时排除该主机，避免上下层重复相加。
            if len(item["net"])==1:
                nic = item["net"][0]
                if None not in (nic["rx_bytes_s"],nic["tx_bytes_s"]):
                    net.append(nic)
        series.append(dict(sampled_at=stamp(start+timedelta(minutes=i)),interval_s=60,
            metrics=dict(cpu=sum(cpu)/len(cpu) if cpu else None,mem=ratio(mem,total),
                         disk=ratio(used,capacity),net_hosts=len(net),
                         rx=sum(n["rx_bytes_s"] for n in net) if net else None,
                         tx=sum(n["tx_bytes_s"] for n in net) if net else None)))
    ranks=[]
    for item in latest.values():
        r=item["row"]
        if (now-r.sampled_at).total_seconds() <= 3*r.interval_s:
            ranks.append(dict(id=r.public_id,name=r.name,scope=r.scope,sampled_at=stamp(r.sampled_at),
                cpu=r.cpu_pct,mem=ratio(r.mem_total_bytes-r.mem_available_bytes,r.mem_total_bytes)
                if r.mem_total_bytes and r.mem_available_bytes is not None else None,
                disk=item.get("fs",{}).get("fs_pct")))
    # 超时是根据最后一次心跳推导的当前状态，不写入伪造的设备事件。
    events = db.execute(text(f"""WITH allowed AS ({scope})
        SELECT h.public_id,h.name,e.action,e.occurred_at FROM allowed h
        JOIN audit_events e ON e.host_id=h.id WHERE e.action IN
        ('host.create','host.edit','agent.bind','agent.rotate','agent.revoke','agent.online','agent.recovered')
        UNION ALL SELECT public_id,name,'agent.timeout',last_seen_at + INTERVAL 45 SECOND
        FROM allowed WHERE last_seen_at<:cutoff
        ORDER BY occurred_at DESC,public_id LIMIT 12"""),
        dict(cutoff=now-timedelta(seconds=45),**access(user))).mappings()
    return dict(start=stamp(start),end=stamp(now),items=series,ranks=ranks,
                events=[dict(r,occurred_at=stamp(r.occurred_at)) for r in events])
