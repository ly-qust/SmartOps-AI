"""只读核对最新 Ubuntu-VM 根盘段。M1.7 单段验收须在采集结束后集中登记。"""
import hashlib
import json
import re
from datetime import timedelta

from sqlalchemy import text

from app.database import PRIVATE, app_engine, verify_instance
from app.queries import RANGE_SQL
from app.security import stamp


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(minutes=10):
    with app_engine().connect() as db:
        verify_instance(db)
        archive = db.execute(text("""
            SELECT ar.archive_id,ar.sha256,ar.manifest,h.id AS host,ar.source_id
            FROM research_archives ar JOIN hosts h ON REPLACE(h.public_id,'-','')=ar.source_id
            WHERE h.name='Ubuntu-VM' AND h.scope='vm' AND ar.scope='vm' AND ar.mount='/'
            ORDER BY ar.start_at DESC LIMIT 1""")).mappings().one()
        require(re.fullmatch("[a-f0-9]{32}", archive.archive_id), "Unexpected archive key")
        folder = PRIVATE / "research" / archive.archive_id
        data = (folder / "disk.jsonl").read_bytes()
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
        require(manifest == json.loads(archive.manifest), "Manifest mismatch")
        require(hashlib.sha256(data).hexdigest() == archive.sha256 == manifest["sha256"],
                "Digest mismatch")
        require(manifest["scope"] == "vm" and manifest["mount"] == "/" and
                manifest["source_id"] == archive.source_id and
                manifest["source"] == "smartops-agent-v1", "Source mismatch")
        rows = db.execute(text("""
            SELECT s.batch_id,s.sampled_at,s.received_at,s.interval_s,s.host_id,
                a.public_id AS binding,d.metrics,d.quality FROM archive_queue q
            JOIN metric_snapshots s ON q.snapshot_id=s.id JOIN agents a ON a.id=s.agent_id
            JOIN metric_devices d ON d.snapshot_id=s.id AND d.kind='filesystem' AND d.device_key='/'
            WHERE q.archive_id=:uid ORDER BY s.sampled_at,q.id LIMIT 1001"""),
            {"uid":archive.archive_id}).mappings().all()
        records = [json.loads(line) for line in data.splitlines()]
        require(0 < len(rows) == len(records) == manifest["received"] <= 1000, "Count mismatch")
        require(len({s.batch_id for s in rows}) == len(rows), "Duplicate batch")
        for s,r in zip(rows,records,strict=True):
            require(s.host_id == archive.host and s.binding == manifest["binding"] and
                    s.interval_s == manifest["period_s"], "Mixed series")
            require(s.batch_id == r["batch_id"] and stamp(s.sampled_at) == r["sampled_at"]
                    and stamp(s.received_at) == r["received_at"], "Point identity mismatch")
            require(json.loads(s.metrics) == r["root"] and json.loads(s.quality) == r["quality"]
                    and r["root"]["filesystem_id"] == manifest["filesystem_id"], "Disk mismatch")
        span = rows[-1].sampled_at - rows[0].sampled_at
        gaps = [(b.sampled_at-a.sampled_at).total_seconds() for a,b in zip(rows,rows[1:])]
        require(span >= timedelta(minutes=minutes) and min(gaps) > 0 and
                max(gaps) <= 1.5 * manifest["period_s"] and not manifest["gaps"],
                f"Insufficient continuous {minutes}-minute coverage")
        print("Verified VM root archive against MySQL and SHA-256")
        print("samples",len(rows),"bytes",len(data),"unavailable",manifest["unavailable"],
              "capacity_changes",sum(r["capacity_changed"] is True for r in records))
        print("start",manifest["start"],"end",manifest["end"],"span",span.total_seconds(),
              "max_step",max(gaps),"events",[e["type"] for e in manifest["events"]])
        if minutes == 30:
            check_run(db, rows)


def check_run(db, rows):
    """比较整次绑定和归档，避免只挑出一段好数据。延时含两端时钟偏差。"""
    run = db.execute(text("""SELECT a.last_heartbeat_seq,s.id,s.sampled_at,s.received_at,
        s.cpu_count,s.mem_total_bytes,JSON_LENGTH(s.details,'$.cores') cores,
        JSON_LENGTH(s.details,'$.blocks') blocks,
        (SELECT COUNT(*) FROM metric_devices d WHERE d.snapshot_id=s.id) devices
        FROM agents a JOIN metric_snapshots s ON a.id=s.agent_id
        WHERE a.public_id=:binding ORDER BY s.sampled_at,s.id LIMIT 1001"""),
        dict(binding=rows[0].binding)).mappings().all()
    require(len(run)==len(rows), "Binding and archive counts differ")
    require(all(r.cpu_count == r.cores and r.blocks and r.devices>=2 for r in run),
            "Missing device details")
    delays = sorted((r.received_at-r.sampled_at).total_seconds() for r in run)
    print("heartbeat high water",run[-1].last_heartbeat_seq,"devices",sum(r.devices for r in run),
          "cores",run[-1].cores,"blocks",run[-1].blocks,"memory",run[-1].mem_total_bytes)
    print("arrival seconds min/median/max",delays[0],delays[len(delays)//2],delays[-1])
    end = run[-1].sampled_at+timedelta(microseconds=1)
    params = dict(host=rows[0].host_id, start=end-timedelta(minutes=5), end=end)
    plan = db.execute(text("EXPLAIN "+RANGE_SQL),params).mappings().one()
    print("5 min query type/key/estimated rows",plan.type,plan["key"],plan.rows)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, choices=[10,30], default=10)
    verify(parser.parse_args().minutes)
