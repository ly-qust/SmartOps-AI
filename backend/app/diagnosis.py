"""AI-0 单问的只读申请校验。没有模型、网络、数据库或任务派发入口。

调用方从已核权的告警构造 Scope，串行提交申请。通过校验仅表示参数在界内，
实际读取、展示和发送仍须分别核权。禁止把模型参数直接作为查询条件。
"""
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_validator

from .contracts import Contract


class Window(Contract, frozen=True):
    start: AwareDatetime = Field(alias="from")
    end: AwareDatetime = Field(alias="to")

    @field_validator("start", "end", mode="before")
    @classmethod
    def explicit_time(cls, value):
        # 拒绝无时区时间和数字时间戳，统一按 UTC 半开区间比较。
        if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value
        ):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("timezone_required")
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            raise ValueError("invalid_time") from None

    @model_validator(mode="after")
    def duration(self):
        if not timedelta(0) < self.end - self.start <= timedelta(hours=1):
            raise ValueError("range_limit")
        return self


class Scope(Window):
    """服务端上下文。日志仅允许复查本次已核实的最终请求。"""
    alert_id: int = Field(strict=True, gt=0, lt=2**63)
    host_id: UUID
    service_id: UUID
    location: str = Field(min_length=1)
    source_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    final_request_id: UUID | None = None


class Alerts(Window):
    service_id: UUID


class Checks(Alerts):
    limit: int = Field(strict=True, ge=1, le=200)


class Metrics(Window):
    metrics: tuple[Literal["cpu", "memory"], ...] = Field(min_length=1, max_length=2)

    @field_validator("metrics")
    @classmethod
    def distinct(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("duplicate_metric")
        return tuple(sorted(values))


class Logs(Window):
    source_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    request_id: UUID
    limit: int = Field(strict=True, ge=1, le=50)


TOOLS = {"get_alerts": Alerts, "get_service_checks": Checks,
         "get_metrics_history": Metrics, "get_logs": Logs}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_key")
    return obj


def _parse(scope, name, raw):
    if type(name) is not str or name not in TOOLS or type(raw) is not bytes or len(raw) > 4096:
        return None
    try:
        args = TOOLS[name].model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
    except (ValueError, RecursionError):
        return None
    if not scope.start <= args.start < args.end <= scope.end:
        return None
    if isinstance(args, Alerts) and args.service_id != scope.service_id:
        return None
    if isinstance(args, Logs) and (
        args.source_id != scope.source_id or args.request_id != scope.final_request_id
        or args.end - args.start > timedelta(minutes=10)
    ):
        return None
    return args


class Question:
    """每个问题独占一个实例。只统计逻辑申请，传输重放由读取协议去重。

    每种工具先允许一次，整个问题仅一次有效空结果可原样重试。
    申请先占位，异常退出也不能释放次数或重新执行。不可并发共享。
    """
    def __init__(self, scope: Scope):
        self.scope = scope
        self.count = 0
        self._seen = set()
        self._empty = {}
        self._retried = False

    def apply(self, name: str, raw: bytes, authorize: Callable[[Scope, str], bool],
              read: Callable[[Scope, Window], str]) -> str:
        """仅供受信任的同步适配器调用。回调只返回状态，不向模型转交原文。"""
        if self.count >= 6:
            return "budget_exhausted"
        self.count += 1
        args = _parse(self.scope, name, raw)
        if type(name) is not str or name not in TOOLS:
            return "denied"
        if name in self._seen:
            previous = self._empty.pop(name, None)
            if self._retried or previous is None or previous != args:
                return "denied"
            self._retried = True
        self._seen.add(name)
        if args is None:
            return "denied"
        try:
            if authorize(self.scope, name) is not True:
                return "denied"
            result = read(self.scope, args)
        except TimeoutError:
            return "timeout"
        if type(result) is not str:
            return "failed"
        if result == "empty" and not self._retried:
            self._empty[name] = args
        return result if result in ("ok", "empty", "timeout", "denied", "truncated") else "failed"
