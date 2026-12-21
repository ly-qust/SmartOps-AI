"""容器来源和回传字段契约。共享队列与 HTTP 路由见 runtime_reads。"""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from .contracts import Contract
from .database import PRIVATE
from .log_reads import Number

CONFIG = PRIVATE / "container-sources.json"
ContainerId = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Label = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$")]
Bytes = Annotated[int, Field(strict=True, ge=0, lt=2**63)]
Count = Annotated[float, Field(strict=True, ge=0, le=1e7)]


class Source(Contract):
    host_id: UUID
    agent_id: UUID
    readers: list[Number] = Field(min_length=1, max_length=100)
    ids: list[ContainerId] = Field(min_length=1, max_length=8)


class Sources(Contract):
    sources: list[Source] = Field(max_length=100)


class Sample(Contract):
    at: AwareDatetime
    cpu: Count | None
    memory: Bytes | None
    rx: Bytes | None
    tx: Bytes | None


class Item(Contract):
    id: ContainerId
    name: Label
    image: str = Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_./:-]{0,155}$")
    digest: str = Field(pattern="^sha256:[a-f0-9]{64}$")
    state: Literal["created","running","paused","restarting","removing","exited","dead"]
    started: AwareDatetime | None
    finished: AwareDatetime | None
    exit_code: Annotated[int, Field(strict=True,ge=0,le=2**32-1)] | None
    networks: list[Label] = Field(max_length=16)
    ports: list[Annotated[str,Field(pattern=r"^([0-9]{1,5} → )?[0-9]{1,5}/(tcp|udp|sctp)$")]] = Field(max_length=64)
    mounts: list[Annotated[str,Field(pattern=r"^(bind|volume|tmpfs|cluster|image) /[a-zA-Z0-9_./…-]{0,127} (ro|rw)$")]] = Field(max_length=16)
    memory_limit: Bytes | None
    cpu_limit: Count | None
    sample: Sample | None


class Result(Contract):
    lease_id: UUID
    status: Literal["ok","restricted","stale","unavailable"]
    observed_at: AwareDatetime
    sampled_at: AwareDatetime | None = None
    items: list[Item] = Field(max_length=8)

    @model_validator(mode="after")
    def consistent(self):
        if self.status != "ok" and self.items or self.status == "ok" and self.sampled_at is None:
            raise ValueError("invalid outcome")
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("duplicate container")
        for item in self.items:
            if item.sample and item.state != "running":
                raise ValueError("unexpected sample")
        return self


class Query(Contract):
    pass
