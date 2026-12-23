"""进程与服务证据的严格字段边界。来源登记、Agent 回传共用资源命名规则。"""
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from .contracts import Contract
from .log_reads import Number, SystemType

ProcessName = Annotated[str,Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,14}$")]
UnitName = Annotated[str,Field(pattern=r"^[A-Za-z0-9_][a-zA-Z0-9_.@-]{0,95}\.service$")]
Property = Annotated[str,Field(pattern="^[a-z0-9-]{1,48}$")]
Percent = Annotated[float,Field(strict=True,ge=0,le=1e7)]


class Source(Contract):
    host_id: UUID
    agent_id: UUID
    readers: list[Number] = Field(min_length=1,max_length=100)


class ProcessSource(Source):
    ids: list[ProcessName] = Field(min_length=1,max_length=32)


class ServiceSource(Source):
    ids: list[UnitName] = Field(min_length=1,max_length=16)


class SystemSource(Source):
    operation: SystemType


class RuntimeSources(Contract):
    command_readers: list[SystemSource] = Field(default_factory=list,max_length=400)
    ps_readers: list[Source] = Field(default_factory=list,max_length=100)
    processes: list[ProcessSource] = Field(default_factory=list,max_length=100)
    services: list[ServiceSource] = Field(default_factory=list,max_length=100)


class Process(Contract):
    name: ProcessName
    pid: Annotated[int,Field(strict=True,ge=1,lt=2**31)]
    started: AwareDatetime
    state: Literal["R","S","D","Z","T","t","X","x","K","W","P","I","exited"]
    cpu: Percent | None
    quality: Literal["valid","warmup","reset","exited"]
    rss: Annotated[int,Field(strict=True,ge=0,lt=2**63)] | None
    memory_pct: Percent | None

    @model_validator(mode="after")
    def check_quality(self):
        if (self.quality=="valid") != (self.cpu is not None):
            raise ValueError("invalid CPU quality")
        if (self.quality=="exited") != (self.state=="exited"):
            raise ValueError("invalid exit state")
        if self.rss is None and self.memory_pct is not None or self.state=="exited" and self.rss is not None:
            raise ValueError("invalid RSS")
        return self


class Service(Contract):
    name: UnitName
    availability: Literal["ok","missing","unavailable"]
    active: Property | None = None
    sub: Property | None = None
    load: Literal["loaded","masked"] | None = None
    result: Property | None = None
    changed: AwareDatetime | None = None
    exit_at: AwareDatetime | None = None
    exit_code: Annotated[int,Field(strict=True,ge=1,le=6)] | None = None
    exit_status: Annotated[int,Field(strict=True,ge=0,le=2**31-1)] | None = None

    @model_validator(mode="after")
    def check_state(self):
        if self.availability != "ok" and self.model_fields_set - {"name","availability"}:
            raise ValueError("unexpected service properties")
        if self.availability=="ok" and not (self.active and self.sub and self.load):
            raise ValueError("incomplete service properties")
        if (self.exit_code is None) != (self.exit_status is None) or self.exit_at and not self.exit_code:
            raise ValueError("invalid exit properties")
        return self


class Evidence(Contract):
    observed_at: AwareDatetime
    lease_id: UUID

    def check_history(self, value):
        if value is not None and (not 1970 <= value.year <= 9998 or
                                  value - self.observed_at > timedelta(seconds=5)):
            raise ValueError("invalid event time")


class PsQuery(Contract):
    question: str = Field(min_length=1, max_length=64)
    model: bool = Field(default=False, strict=True)


class PsRow(Contract):
    pid: int = Field(strict=True, ge=1, lt=2**31)
    ppid: int = Field(strict=True, ge=0, lt=2**31)


class CommandResult(Evidence):
    started: AwareDatetime
    ended: AwareDatetime
    status: Literal["ok","restricted","failed","timeout","unavailable","limit"]
    exit_code: Annotated[int,Field(strict=True,ge=-127,le=255)] | None
    truncated: bool = Field(strict=True)

    @model_validator(mode="after")
    def consistency(self):
        if not self.started <= self.ended <= self.observed_at or self.ended-self.started > timedelta(seconds=5):
            raise ValueError("invalid timing")
        if self.status == "ok" and self.exit_code != 0 or self.status == "failed" and not self.exit_code:
            raise ValueError("invalid exit")
        if self.status not in ("ok","failed") and self.exit_code is not None:
            raise ValueError("unexpected exit")
        return self


class PsResult(CommandResult):
    items: list[PsRow] = Field(max_length=1000)

    @model_validator(mode="after")
    def rows(self):
        if (self.status == "ok") != bool(self.items) or len({p.pid for p in self.items}) != len(self.items):
            raise ValueError("invalid rows")
        return self


Capacity = Annotated[str,Field(pattern=r"^[0-9]{1,6}(?:\.[0-9]{1,3})?(?:[KMGTPE]i?|B)?$")]


class MemoryRow(Contract):
    total: Capacity
    used: Capacity
    available: Capacity


class DiskRow(MemoryRow):
    root: bool = Field(strict=True)
    percent: int = Field(strict=True,ge=0,le=999)


class PortRow(Contract):
    protocol: Literal["tcp","udp"]
    port: int = Field(strict=True,ge=1,le=65535)


class UptimeRow(Contract):
    minutes: int = Field(strict=True,ge=0,lt=2**31)
    load1: Percent
    load5: Percent
    load15: Percent


class SystemResult(CommandResult):
    operation: SystemType
    items: list[DiskRow | MemoryRow | PortRow | UptimeRow] = Field(max_length=500)

    @model_validator(mode="after")
    def rows(self):
        row, minimum, maximum = {
            "commands.df.v1":(DiskRow,1,200), "commands.free.v1":(MemoryRow,1,1),
            "commands.ss.v1":(PortRow,0,500), "commands.uptime.v1":(UptimeRow,1,1)
        }[self.operation]
        if self.status == "ok":
            if not minimum <= len(self.items) <= maximum or any(type(v) is not row for v in self.items):
                raise ValueError("wrong projection")
        elif self.items:
            raise ValueError("invalid failure")
        return self


class ProcessResult(Evidence):
    status: Literal["ok","restricted","unavailable","limit"]
    truncated: bool = Field(default=False,strict=True)
    items: list[Process] = Field(max_length=180)

    @model_validator(mode="after")
    def identities(self):
        if self.status!="ok" and (self.items or self.truncated):
            raise ValueError("invalid process outcome")
        if len({(p.pid,p.started) for p in self.items}) != len(self.items):
            raise ValueError("duplicate process")
        for item in self.items:
            self.check_history(item.started)
        return self


class ServiceResult(Evidence):
    status: Literal["ok","restricted","unavailable","unsupported"]
    items: list[Service] = Field(max_length=16)

    @model_validator(mode="after")
    def identities(self):
        if (self.status=="ok") != bool(self.items) or len({s.name for s in self.items})!=len(self.items):
            raise ValueError("invalid service outcome")
        for item in self.items:
            self.check_history(item.changed)
            self.check_history(item.exit_at)
        return self
