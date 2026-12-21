"""多源副本的来源授权、查询约束和交付校验。不接收原始行、路径或命令。"""
from datetime import datetime, timedelta
import re
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_validator

from .contracts import Contract
from .database import PRIVATE
from .log_reads import Key, Number

CONFIG = PRIVATE / "log-sources.json"
Level = Literal["debug","info","warning","error","critical"]
SENSITIVE = re.compile(r"password|passwd|pwd\b|secret|token|authorization|cookie|api[-_ ]?key|bearer|credential|private key|密码|密钥|口令|令牌|[?&]\w+=|@|access[-_ ]?key|session[-_ ]?id|signature|[a-z0-9_+/=-]{32,}",re.I)


class Source(Contract):
    source: Key
    kind: Literal["linux","service","container"]
    target: str = Field(min_length=1,max_length=104)
    host_id: UUID
    agent_id: UUID
    readers: list[Number] = Field(min_length=1,max_length=100)

    @model_validator(mode="after")
    def identity(self):
        patterns={"linux":"[a-z][a-z0-9_-]{0,31}","container":"[a-f0-9]{64}",
                  "service":r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]{0,95}\.service"}
        if not re.fullmatch(patterns[self.kind],self.target):
            raise ValueError("invalid log identity")
        return self

    def public(self):
        return self.model_dump(include={"source","kind","target"})


class Sources(Contract):
    sources: list[Source] = Field(max_length=128)


def sources(host):
    try:
        if CONFIG.stat().st_size > 131072:
            return {}
        data=Sources.model_validate_json(CONFIG.read_bytes())
        selected=[s for s in data.sources if str(s.host_id)==host]
        result={s.source:s for s in selected}
        if len(result)==len(selected) and len(selected)<=32:
            return result
    except (ValueError,OSError):
        pass
    return {}


class Query(Contract):
    source: Key
    start: AwareDatetime
    stop: AwareDatetime
    level: Level | Literal[""] = ""
    keyword: str = Field(default="",max_length=64)
    limit: int = Field(strict=True,ge=1,le=50,default=20)
    order: Literal["asc","desc"] = "desc"

    @model_validator(mode="after")
    def bounds(self):
        if not (1970<=self.start.year<=9998 and 1970<=self.stop.year<=9998
                and timedelta(0)<self.stop-self.start<=timedelta(minutes=10)):
            raise ValueError("invalid window")
        if self.keyword and (not self.keyword.isprintable() or not self.keyword.strip()
                             or re.search(r"[\[\]{}()*+?^$|\\]",self.keyword)):
            raise ValueError("literal keyword required")
        return self


class Next(Contract):
    after: UUID


class Cursor(Contract):
    end: int = Field(strict=True,ge=0,lt=2**63)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    index: int = Field(strict=True,ge=1,lt=4096)


class Line(Contract):
    at: AwareDatetime
    position: int = Field(strict=True,ge=0,lt=4096)
    level: Level
    message: str = Field(max_length=240)

    @field_validator("message")
    @classmethod
    def mask(cls,value):
        if SENSITIVE.search(value) or any(not c.isprintable() for c in value):
            return "[已脱敏]"
        return value


class Result(Contract):
    lease_id: UUID
    observed_at: AwareDatetime
    status: Literal["ok","rotated","restricted","timeout","unavailable","truncated","invalid"]
    partial: bool = Field(strict=True)
    cursor: Cursor | None
    items: list[Line] = Field(max_length=50)

    def matches(self,params,boundary=None):
        if self.status!="ok":
            return not (self.items or self.cursor or self.partial)
        previous=params["cursor"]
        if len(self.items)>params["limit"] or (previous and not self.items):
            return False
        if self.cursor:
            if len(self.items)!=params["limit"] or self.cursor.index!=(previous["index"] if previous else 0)+len(self.items):
                return False
            if previous and (self.cursor.end!=previous["end"] or self.cursor.fingerprint!=previous["fingerprint"]):
                return False
        query=Query.model_validate({k:params[k] for k in Query.model_fields})
        keys=[]
        for item in self.items:
            if not query.start<=item.at<query.stop or query.level and item.level!=query.level:
                return False
            if query.keyword.casefold() not in item.message.casefold():
                return False
            keys.append((item.at,item.position))
        if boundary:
            edge=(datetime.fromisoformat(boundary[0]),boundary[1])
            if keys[0]==edge or (keys[0]<edge)!=(query.order=="desc"):
                return False
        return len({k[1] for k in keys})==len(keys) and keys==sorted(keys,reverse=query.order=="desc")
