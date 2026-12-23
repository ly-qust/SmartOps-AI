"""仅由单进程本机控制台挂载。密钥只写入当前用户 DPAPI 密文或进程内存。"""
import ctypes as c
import json
import os
import sys
from threading import Lock
from typing import Literal
from uuid import UUID

from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Request
from pydantic import Field, SecretStr, StrictBool, StrictInt
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import command_model as cm, security as sec
from .contracts import Contract
from .database import verify_instance
from .qwen_contract import HOST

router = APIRouter(prefix="/api/v1")
PATH = "/model-center"


class Options(Contract):
    enabled: StrictBool
    persistent: StrictBool
    transcript: StrictBool
    diagnosis: StrictBool
    limit: StrictInt = Field(ge=4, le=7)


class Change(Contract):
    revision: UUID
    password: SecretStr = Field(min_length=1, max_length=128)
    action: Literal["save", "clear"]
    key: SecretStr | None = Field(default=None, min_length=12, max_length=256)
    options: Options | None = None


class Blob(c.Structure):
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


def dpapi(raw, *, decrypt=False):
    """仅 Windows 当前用户。禁止交互弹窗，释放系统分配的明文缓冲区。"""
    buf = c.create_string_buffer(raw)
    source, result = Blob(len(raw), c.addressof(buf)), Blob()
    crypt = c.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    try:
        if not fn(c.byref(source), None, None, None, None, 1, c.byref(result)):
            raise OSError("dpapi")
        return c.string_at(result.data, result.size)
    finally:
        c.memset(c.addressof(buf), 0, len(buf))
        if result.data:
            c.memset(result.data, 0, result.size)
            c.windll.kernel32.LocalFree(c.c_void_p(result.data))


def count(db):
    return db.scalar(text("SELECT COUNT(*) FROM audit_events WHERE action=:action"), dict(action=cm.ACTION))


class Center:
    """状态只在本机实例锁内恢复。更换配置与模型请求互斥，旧提议随旧 Provider 失效。"""
    def __init__(self, home, login, uid):
        self.path = home / "model-v1" / "qwen.dpapi"
        self.owner = dict(login=login, uid=uid, model=cm.MODEL, host=HOST)
        self.revision = sec.new_id()
        self.guard = Lock()
        self.options = self.model = None
        self.damaged = False
        try:
            self.check_path()
            if self.path.exists():
                if self.path.stat().st_size > 8192:
                    raise ValueError()
                obj = json.loads(dpapi(self.path.read_bytes(), decrypt=True))
                if obj["owner"] != self.owner:
                    raise ValueError()
                options = Options.model_validate(obj["options"])
                if not options.persistent:
                    raise ValueError()
                self.model = self.provider(options, obj["key"])
                self.options = options
        except (OSError, ValueError, KeyError, TypeError):
            self.damaged = True

    def check_path(self):
        if (sys.platform != "win32" or sys.version_info < (3, 12, 4)
                or self.path.resolve() != self.path):
            raise OSError("unsafe_store")

    def provider(self, options, key):
        if options.limit * cm.RESERVE > 881664:
            raise ValueError()
        model = cm.Provider(self.owner["login"], options.limit, 9, key, diagnosis=options.diagnosis)
        model.admin_id = self.owner["uid"]
        model.allow_transcript = options.transcript
        return model

    def store(self, options, model):
        self.check_path()
        if not options or not options.persistent:
            self.path.unlink(missing_ok=True)
            return
        sealed = dpapi(json.dumps(dict(owner=self.owner, options=options.model_dump(),
                                       key=model._key)).encode())
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        self.check_path()
        tmp = self.path.with_name(sec.new_id()+".tmp")
        try:
            with tmp.open("xb") as f:
                f.write(sealed)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def status(self, used):
        return dict(revision=self.revision, configured=self.model is not None, damaged=self.damaged,
                    options=self.options, used=used, reserve=cm.RESERVE, model=cm.MODEL,
                    base_url="https://"+HOST+"/compatible-mode/v1")


def authorized(request, db, user):
    state = request.app.state
    center = getattr(state, "model_center", None)
    if (not center or request.url.scheme != "https" or request.url.hostname != "127.0.0.1"
            or not request.client or request.client.host != "127.0.0.1" or request.query_params
            or user.login != center.owner["login"] or user.id != center.owner["uid"]
            or getattr(state, "course", None) or getattr(state, "ps_selector", None)):
        sec.reject(db, request, 403, "center_disabled", user.id)
    return center


@router.get(PATH)
def status(request: Request, db: Session = Depends(sec.db_session), user=Depends(sec.admin)):
    center = authorized(request, db, user)
    with center.guard:
        return center.status(count(db))


@router.post(PATH)
def change(data: Change, request: Request, db: Session = Depends(sec.db_session), user=Depends(sec.session_user)):
    center = authorized(request, db, user)
    if user.role != "admin":
        sec.reject(db, request, 403, "forbidden", user.id)
    digest = db.scalar(text("SELECT password_hash FROM users WHERE id=:id"), dict(id=user.id))
    db.rollback()
    try:
        sec.PASSWORDS.verify(digest, data.password.get_secret_value())
    except VerificationError:
        verify_instance(db.connection())
        sec.reject(db, request, 403, "reauth_failed", user.id)
    with center.guard:
        verify_instance(db.connection())
        if str(data.revision) != center.revision:
            sec.reject(db, request, 409, "center_stale", user.id)
        previous = center.model
        if previous and not previous.operation.acquire(False):
            sec.reject(db, request, 409, "center_busy", user.id)
        try:
            # 慢速口令验证后，重新锁定管理员和会话，避免撤权期间提交。
            sec.admin(request, db, user)
            if digest != db.scalar(text("SELECT password_hash FROM users WHERE id=:id FOR SHARE"), dict(id=user.id)):
                sec.reject(db, request, 403, "reauth_failed", user.id)
            used = count(db)
            options, model = data.options, None
            if data.action == "save":
                if not options or (not data.key and not previous):
                    sec.reject(db, request, 422, "key_required", user.id)
                if options.enabled and not 3 <= used < options.limit:
                    sec.reject(db, request, 409, "model_budget", user.id)
                try:
                    model = center.provider(options, data.key.get_secret_value() if data.key else previous._key)
                except ValueError:
                    sec.reject(db, request, 422, "invalid_key", user.id)
                if previous:
                    model.last = previous.last
            elif options or data.key:
                sec.reject(db, request, 422, "invalid_parameters", user.id)
            # 文件替换和数据库提交不属于同一事务。先留存意图，再重查权限并记录完成。
            sec.audit(db, request, "ai.config."+data.action, user.id, result="pending")
            db.commit()
            verify_instance(db.connection())
            sec.admin(request, db, user)
            if digest != db.scalar(text("SELECT password_hash FROM users WHERE id=:id FOR SHARE"), dict(id=user.id)):
                sec.reject(db, request, 403, "reauth_failed", user.id)
            try:
                center.store(options, model)
            except OSError:
                sec.reject(db, request, 503, "center_storage", user.id)
            center.revision = sec.new_id()
            center.options, center.model, center.damaged = options, model, False
            request.app.state.command_model = model if options and options.enabled else None
            sec.audit(db, request, "ai.config."+data.action, user.id)
            db.commit()
            return center.status(used)
        finally:
            if previous:
                previous.operation.release()
