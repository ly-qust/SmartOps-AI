"""独立读取进程的单次领取和回传。类型与处理函数由本地入口绑定。"""
import json
from datetime import datetime, timezone
from uuid import UUID

import httpx


def poll_once(http, identity, kind, adapter, *, source=None, result_path="result"):
    """仅在后端接受回传时返回 True。网络重试复用整份回传，不重复读取。"""
    if result_path not in ("result", "container-result", "process-result", "service-result", "log-page", "ps-result","system-result"):
        raise ValueError("invalid result endpoint")
    headers = {"Authorization": "Bearer " + identity["token"]}
    selection = {"type": kind}
    if source is not None:
        selection["source"] = source
    reply = http.post("agent/read-requests/claim", headers=headers, json=selection)
    if reply.status_code == 204:
        return False
    job = reply.raise_for_status().json()
    if not isinstance(job, dict) or job.get("type") != kind:
        raise ValueError("unexpected task")
    if set(job) != {"read_id", "lease_id", "type", "params", "expires_at", "max_bytes"}:
        raise ValueError("invalid task")
    limit = job["max_bytes"]
    if (type(limit) is not int or not 0 < limit <= 65536 or not isinstance(job["params"], dict)
            or not all(isinstance(job[key], str) for key in ("read_id", "lease_id", "expires_at"))):
        raise ValueError("invalid task")
    rid = str(UUID(job["read_id"]))
    lease = str(UUID(job["lease_id"]))
    until = datetime.fromisoformat(job["expires_at"])
    if until.tzinfo is None or until <= datetime.now(timezone.utc):
        return False
    result = adapter(job["params"])
    payload = dict(result, lease_id=lease, observed_at=datetime.now(timezone.utc).isoformat())
    # 按实际发送的 UTF-8 字节计数，避免序列化差异导致超限。
    content = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    if len(content) > limit:
        raise ValueError("result too large")
    for attempt in range(2):
        if until <= datetime.now(timezone.utc):
            return False
        try:
            response = http.post(f"agent/read-requests/{rid}/{result_path}", content=content,
                                 headers={**headers, "Content-Type": "application/json"})
            # 发起账号撤权仅终止这一项读取，Agent 身份失效仍走原有拒绝路径。
            if response.status_code == 403 and result_path in ("ps-result","system-result") and len(response.content)<1024:
                try:
                    if response.json()["error"]["code"]=="runtime_denied":
                        return False
                except (ValueError, KeyError, TypeError):
                    pass
            if response.status_code == 409:
                return False
            response.raise_for_status()
            return True
        except httpx.TransportError:
            if attempt:
                raise
