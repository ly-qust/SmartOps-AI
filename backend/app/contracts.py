from datetime import timedelta
from ipaddress import IPv4Address
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (AwareDatetime, BaseModel, ConfigDict, Field, SecretStr,
                      StrictFloat, StrictInt, model_validator)

Quality = Literal["valid", "missing", "warmup", "unsupported", "reset", "denied"]
Interval = Literal[5, 15, 30, 60]
Count = Annotated[StrictInt, Field(ge=0, le=2**63-1)]
Value = Annotated[StrictFloat, Field(ge=0, le=1e19)]
Percent = Annotated[StrictFloat, Field(ge=0, le=100)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Login(Contract):
    login: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    password: SecretStr = Field(min_length=1, max_length=128)


class Host(Contract):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[\w.-][\w. -]*$")
    scope: Literal["vm", "wsl2", "linux", "container"]
    interval_s: Interval = 15


class Registration(Contract):
    hostname: str = Field(min_length=1, max_length=253, pattern=r"^[\w.-]+$")
    os: str = Field(min_length=1, max_length=128, pattern=r"^[^\p{C}]+$")
    version: str = Field(pattern=r"^[0-9.]{1,32}$")


class Heartbeat(Contract):
    seq: StrictInt = Field(gt=0, le=2**63-1)
    run_id: UUID
    sent_at: AwareDatetime


class Metrics(Contract):
    cpu_pct: Percent | None
    cpu_count: Count | None = Field(gt=0, le=1000000)
    load_1: Value | None
    load_5: Value | None
    load_15: Value | None
    mem_total_bytes: Count | None
    mem_available_bytes: Count | None
    mem_pct: Percent | None
    swap_total_bytes: Count | None
    swap_used_bytes: Count | None
    swap_pct: Percent | None
    uptime_s: Value | None

    @model_validator(mode="after")
    def capacities(self):
        for used, total in ((self.mem_available_bytes, self.mem_total_bytes),
                            (self.swap_used_bytes, self.swap_total_bytes)):
            if used is not None and total is not None and used > total:
                raise ValueError("capacity mismatch")
        return self


class Network(Contract):
    rx_bytes: Count | None
    tx_bytes: Count | None
    rx_bytes_s: Value | None
    tx_bytes_s: Value | None


class Disk(Contract):
    fs_total_bytes: Count | None
    fs_used_bytes: Count | None
    fs_free_bytes: Count | None
    fs_pct: Percent | None
    filesystem_id: str | None = Field(pattern="^[a-f0-9]{32}$")


def check_quality(metrics, quality):
    values = metrics.model_dump()
    if set(quality) - values.keys():
        raise ValueError("unknown field")
    for key, value in values.items():
        if (value is None) != (quality.get(key, "valid") != "valid"):
            raise ValueError("inconsistent quality")


class Device(Contract):
    kind: Literal["network", "filesystem"]
    device_key: str = Field(min_length=1, max_length=128, pattern=r"^[\w./:@-]+$")
    metrics: Network | Disk
    quality: dict[str, Quality]

    @model_validator(mode="after")
    def valid(self):
        if (self.kind == "network") != isinstance(self.metrics, Network):
            raise ValueError("device type")
        if self.kind == "filesystem":
            if self.device_key != "/":
                raise ValueError("only root supported")
            disk = self.metrics
            if None not in (disk.fs_used_bytes, disk.fs_free_bytes, disk.fs_total_bytes):
                if disk.fs_used_bytes + disk.fs_free_bytes > disk.fs_total_bytes:
                    raise ValueError("disk capacity mismatch")
        check_quality(self.metrics, self.quality)
        return self


class Block(Contract):
    read_bytes: Value | None
    write_bytes: Value | None
    read_count: Value | None
    write_count: Value | None
    read_ms: Value | None
    write_ms: Value | None


class Mount(Contract):
    total: Count
    used: Count
    free: Count
    pct: Percent

    @model_validator(mode="after")
    def capacities(self):
        if self.used+self.free > self.total:
            raise ValueError("mount capacity mismatch")
        return self


DeviceName = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[\w./:@-]+$")]


class Details(Contract):
    quality: dict[Literal["cores","blocks","ipv4","cached_bytes","processes","connections",
                          "/home","/var","/boot","/data"], Quality | Literal["truncated"]] | None = None
    cores: list[Percent | None] = Field(max_length=1024)
    blocks: dict[DeviceName, Block] = Field(max_length=256)
    mounts: dict[Literal["/home", "/var", "/boot", "/data"], Mount]
    ipv4: dict[DeviceName, IPv4Address] = Field(max_length=512)
    processes: Count | None
    connections: Count | None
    cached_bytes: Count | None
    user_s: Value | None
    system_s: Value | None
    user_pct: Percent | None
    system_pct: Percent | None


class Snapshot(Contract):
    details: Details | None = None
    schema_version: Literal[1]
    batch_id: UUID
    sampled_at: AwareDatetime
    interval_s: Interval
    metrics: Metrics
    devices: list[Device] = Field(min_length=1, max_length=512)
    quality: dict[str, Quality]

    @model_validator(mode="after")
    def valid(self):
        if self.sampled_at.utcoffset() != timedelta(0):
            raise ValueError("UTC required")
        keys = {(d.kind, d.device_key) for d in self.devices}
        if len(keys) != len(self.devices) or ("filesystem", "/") not in keys:
            raise ValueError("duplicate device or missing root")
        check_quality(self.metrics, self.quality)
        return self
