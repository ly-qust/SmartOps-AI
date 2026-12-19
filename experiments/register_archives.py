"""Drain up to 1000 committed root filesystem samples. Run from the repository root."""
import argparse
import json
from datetime import datetime, timezone
from collections import defaultdict
from uuid import uuid4

from sqlalchemy import text

from backend.app.database import app_engine, verify_instance
from backend.app.security import stamp
from experiments.archive_disk import publish


def drain(event=None):
    with app_engine().begin() as db:
        verify_instance(db)
        rows = db.execute(text("""SELECT q.id, h.public_id, h.scope, a.public_id AS binding,
            s.interval_s,s.sampled_at,s.received_at,s.batch_id,d.metrics,d.quality
            FROM archive_queue q JOIN metric_snapshots s ON q.snapshot_id=s.id
            JOIN hosts h ON h.id=s.host_id JOIN agents a ON a.id=s.agent_id
            JOIN metric_devices d ON d.snapshot_id=s.id AND d.kind='filesystem' AND d.device_key='/'
            WHERE q.archive_id IS NULL AND h.scope<>'test'
            ORDER BY q.id LIMIT 1000 FOR UPDATE OF q SKIP LOCKED""")).mappings().all()
        groups = defaultdict(list)
        for r in rows:
            disk = json.loads(r.metrics)
            # Never infer a filesystem identity when a mount is unreadable.
            key = (r.public_id.replace("-", ""), r.scope, r.binding, r.sampled_at.date().isoformat(),
                   r.interval_s, disk["filesystem_id"] or "unknown-" + r.batch_id)
            groups[key].append((r, disk))
        for key, group in groups.items():
            source, scope, binding, date, period, fs = key
            group.sort(key=lambda item: (item[0].sampled_at, item[0].id))
            records = []
            gaps = []
            previous = None
            for row, disk in group:
                if previous:
                    diff = (row.sampled_at - previous["time"]).total_seconds()
                    if diff > period * 1.5:
                        gaps.append({"start": stamp(previous["time"]), "end": stamp(row.sampled_at),
                                     "estimated_missing": round(diff / period) - 1})
                records.append(dict(batch_id=row.batch_id, sampled_at=stamp(row.sampled_at),
                                    received_at=stamp(row.received_at), root=disk,
                                    quality=json.loads(row.quality),
                                    capacity_changed=None if not previous else
                                    disk["fs_total_bytes"] != previous["total"]))
                previous = {"time": row.sampled_at, "total": disk["fs_total_bytes"]}
            manifest = dict(source="smartops-agent-v1", source_id=source, scope=scope, binding=binding,
                            date_utc=date, period_s=period, filesystem_id=fs, mount="/",
                            start=records[0]["sampled_at"], end=records[-1]["sampled_at"],
                            received=len(group), gaps=gaps, events=[],
                            unavailable=sum(bool(r["quality"]) for r in records),
                            definition="psutil.disk_usage('/'): total,used,free bytes; percent of user-visible capacity",
                            coverage="observed interval only; unknown between segments")
            if event and event["source_id"] == source and manifest["start"] <= event["at"] <= manifest["end"]:
                manifest["events"].append(event)
            uid = uuid4().hex
            publish(records, manifest, uid)
            db.execute(text("""INSERT INTO research_archives
                (archive_id,source_id,scope,mount,start_at,end_at,sha256,manifest)
                VALUES (:uid,:source,:scope,'/',:start,:end,:sha,:manifest)"""),
                dict(uid=uid,source=source,scope=scope,start=group[0][0].sampled_at,
                     end=group[-1][0].sampled_at,sha=manifest["sha256"],manifest=json.dumps(manifest)))
            db.execute(text("UPDATE archive_queue SET archive_id=:uid WHERE id=:pk"),
                       [dict(uid=uid, pk=r.id) for r,_ in group])
        return len(rows), len(groups)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", choices=("pause", "resume", "capacity_change", "lab_start"))
    parser.add_argument("--host")
    parser.add_argument("--at", help="UTC event time with timezone")
    args = parser.parse_args()
    event = None
    if args.event or args.at or args.host:
        if not all((args.event, args.at, args.host)):
            parser.error("supply event, host UUID and timestamp together")
        instant = datetime.fromisoformat(args.at)
        if not instant.tzinfo:
            parser.error("explicit timezone required")
        event = dict(type=args.event, source_id=args.host.replace("-", ""),
                     at=stamp(instant.astimezone(timezone.utc).replace(tzinfo=None)))
    print("Registered samples and segments:", drain(event))
