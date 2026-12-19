"""Save the disk subset of L1 JSONL locally. No host identifiers in the archive."""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def summarize(rows, source_id, scope):
    first = rows[0]
    count = first["expected"]
    period = first["interval_s"]
    if not (2 <= count <= 3600 and 0.2 <= period <= 60):
        raise ValueError("invalid capture settings")
    records = []
    gaps = []
    prev = -1
    last_ts = None
    for row in rows:
        idx = row["index"]
        stamp = datetime.fromisoformat(row["sampled_at"])
        if (row["source"] != "linux-proc-statvfs-v1" or row["expected"] != count
                or row["interval_s"] != period or not prev < idx < count
                or stamp.tzinfo is None or (last_ts and stamp <= last_ts)):
            raise ValueError("inconsistent or unordered samples")
        if last_ts and (stamp - last_ts).total_seconds() > 1.5 * period:
            gaps.append([prev, idx])
        prev, last_ts = idx, stamp
        disk = row["root"]
        fields = ("total_B", "used_B", "available_B")
        if disk is not None:
            disk = {key: disk[key] for key in fields}
            if not all(type(v) is int and v >= 0 for v in disk.values()):
                raise ValueError("invalid disk fields")
        if (disk is None) != (row["quality"]["root"] != "valid"):
            raise ValueError("invalid disk quality")
        records.append({"index": idx, "sampled_at": stamp.astimezone(timezone.utc).isoformat(),
                        "root": disk, "quality": row["quality"]["root"]})
    missing = sorted(set(range(count)) - {r["index"] for r in records})
    summary = {
        "source_id": source_id, "scope": scope, "source": first["source"], "mount": "/",
        "start": records[0]["sampled_at"], "end": records[-1]["sampled_at"],
        "period_s": period, "expected": count, "received": len(records),
        "missing_slots": missing, "long_intervals": gaps,
        "unavailable": sum(r["root"] is None for r in records),
    }
    return records, summary


def publish(records, manifest, archive_id, *, directory=None):
    """Publish complete disk captures only. An incomplete directory has no manifest."""
    if not re.fullmatch("[0-9a-f]{32}", archive_id):
        raise ValueError("invalid archive id")
    data = b"".join((json.dumps(r, allow_nan=False) + "\n").encode() for r in records)
    manifest["sha256"] = hashlib.sha256(data).hexdigest()
    if directory is None:
        directory = Path(__file__).resolve().parents[1] / ".local" / "research"
    target = directory / archive_id
    target.mkdir(mode=0o700, parents=True)
    path = target / "disk.jsonl"
    path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise OSError("archive readback failed")
    tmp = target / "manifest.tmp"
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    tmp.replace(target / "manifest.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--scope", choices=("wsl2", "vm", "linux", "container"), required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", args.source_id):
        parser.error("use a pseudonymous source label")
    rows = [json.loads(line) for line in sys.stdin if line.strip()]
    if not rows:
        parser.error("no input, no archive written")
    records, manifest = summarize(rows, args.source_id, args.scope)
    publish(records, manifest, uuid4().hex)
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
