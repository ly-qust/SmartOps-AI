"""单实例离线策略与逐次同意。私有目录随实例隔离，进程重启使所有待确认失效。"""
import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field, StrictBool, model_validator

from . import database, function_calling, log_reads, sites
from .contracts import Contract
from .management import Admin, DB
from .security import audit, fail, new_id, one, reject

router = APIRouter(prefix="/api/v1/ai")
lock = threading.RLock()
Login = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")]


class Settings(Contract):
    enabled: StrictBool = False
    model: Literal["offline-v1"] = "offline-v1"
    purpose: Literal["incident"] = "incident"
    key_ref: Literal["none", "deployment:incident"] = "none"
    timeout_s: int = Field(default=5, strict=True, ge=1, le=5)
    max_tools: int = Field(default=4, strict=True, ge=1, le=6)
    cost_limit: int = Field(default=0, strict=True, ge=0, le=0)
    source: log_reads.Key | None = None
    senders: list[Login] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_policy(self):
        if bool(self.source) != bool(self.senders) or len(set(self.senders)) != len(self.senders):
            raise ValueError("invalid_scope")
        return self


class Policy(Contract):
    revision: UUID
    settings: Settings
    binding: str | None = None
    routing: str | None = None


class Save(Contract):
    revision: UUID
    settings: Settings


def digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def load():
    path = database.DB_DIR / "ai-offline.json"
    try:
        return Policy.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Policy(revision=UUID(int=0), settings=Settings())
    except ValueError:
        fail(503, "invalid_policy")


def source_config():
    try:
        if log_reads.CONFIG.stat().st_size <= 16384:
            return log_reads.Source.model_validate_json(log_reads.CONFIG.read_bytes())
    except (OSError, ValueError):
        pass
    return None


@router.get("/policy")
def policy(user: sites.User):
    p = load()
    public = dict(enabled=p.settings.enabled, model=p.settings.model, revision=p.revision,
                  network=False, cost_limit=0, loopback=p.routing is not None)
    if user.role == "admin":
        cfg = source_config()
        profile = function_calling.profile()
        public.update(settings=p.settings, available_source=cfg.source if cfg else None,
                      profile=profile, key_set=function_calling.key_path().is_file(),
                      local_profile=bool(profile and profile.local()))
    return public


@router.put("/policy")
def save(data: Save, request: Request, db: DB, user: Admin):
    cfg = source_config()
    settings = data.settings
    binding = None
    if settings.source:
        if not cfg or cfg.source != settings.source:
            reject(db, request, 422, "invalid_policy", user.id)
        binding = hashlib.sha256(cfg.model_dump_json(exclude={"readers"}).encode()).hexdigest()
        for login in settings.senders:
            if not one(db, "SELECT id FROM users WHERE BINARY login=:name AND disabled_at IS NULL", name=login):
                reject(db, request, 422, "invalid_policy", user.id)
    routing = None
    if settings.key_ref != "none" and settings.enabled:
        profile = function_calling.profile()
        if not profile or not profile.local() or not function_calling.key_path().is_file():
            reject(db, request, 422, "invalid_policy", user.id)
        routing = digest(profile.model_dump())
    candidate = Policy(revision=new_id(), settings=settings, binding=binding, routing=routing)
    with lock:
        if load().revision != data.revision:
            reject(db, request, 409, "policy_changed", user.id)
        # 先写同目录临时文件并校验，审计不能落库时不切换策略。
        path = database.DB_DIR / "ai-offline.json"
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(candidate.model_dump_json().encode())
        try:
            audit(db, request, "ai.policy."+str(candidate.revision), user.id, result="prepared")
            db.commit()
            os.replace(tmp.name, path)
            pending.clear()
        finally:
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
    return dict(revision=candidate.revision, settings=settings, network=False, loopback=bool(routing))


@dataclass
class Pending:
    """只保存定位信息和摘要，不缓存片段、问题或报告。"""
    uid: int
    sid: int
    revision: UUID
    aid: int
    host: UUID
    checksum: str
    expires: float
    previewed: bool = False


pending: dict[str, Pending] = {}


def reserve(user, policy, aid, host, payload):
    with lock:
        now = time.monotonic()
        for key, item in list(pending.items()):
            if item.expires <= now or item.sid == user.sid:
                del pending[key]
        if len(pending) >= 512 or load().revision != policy.revision:
            return None
        key = new_id()
        pending[key] = Pending(user.id, user.sid, policy.revision, aid, host, digest(payload), now+120)
        return key


def claim(key, user, consume=False):
    """按会话领取。确认或拒绝先原子取走，之后即使校验失败也不复用。"""
    with lock:
        item = pending.get(key)
        if not item or (item.uid, item.sid) != (user.id, user.sid):
            return None
        if item.expires <= time.monotonic() or load().revision != item.revision:
            pending.pop(key)
            return None
        if consume:
            pending.pop(key)
        return item
