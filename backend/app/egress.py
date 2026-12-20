"""M2 私有出口。只有部署者可以定义精确目的地，数据库和浏览器只选名称。"""
import asyncio
import hashlib
import ipaddress
import re
import socket
import ssl
import time
from typing import Annotated, Literal

from pydantic import Field, SecretStr, model_validator

from .contracts import Contract
from .database import PRIVATE
from .security import new_id

CONFIG = PRIVATE / "sites.json"
Key = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Address = Annotated[str, Field(max_length=180, pattern=r"^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+$")]


class Denied(Exception):
    """本地策略限制，不能推断目标宕机。"""


def address(value):
    ip = ipaddress.ip_address(value)
    if (ip.is_unspecified or ip.is_link_local or ip.is_multicast or ip.is_reserved and not ip.is_loopback
            or getattr(ip, "ipv4_mapped", None) or "%" in value
            or ip == ipaddress.ip_address("100.100.100.200")):
        raise ValueError("unsafe address")
    return str(ip)


class Peer(Contract):
    host: str = Field(max_length=253, pattern=r"^[a-z0-9][a-z0-9.-]*$")
    port: int = Field(ge=1,le=65535)
    ips: list[str] = Field(min_length=1,max_length=16)
    ca: str | None = None

    @model_validator(mode="after")
    def validate_peer(self):
        self.ips = [address(ip) for ip in self.ips]
        if self.ca:
            ssl.create_default_context(cafile=self.ca)
        return self

    def identity(self):
        return hashlib.sha256(self.model_dump_json(exclude={"password"}).encode()).hexdigest()


class Endpoint(Peer):
    scheme: Literal["http","https"]
    path: str = Field(default="/",max_length=512,pattern=r"^/[a-zA-Z0-9_./~-]*$")
    location: Key = Field(max_length=32)

    @model_validator(mode="after")
    def path_only(self):
        if "//" in self.path or ".." in self.path.split("/"):
            raise ValueError("canonical path required")
        return self


class Mail(Peer):
    mode: Literal["smtps","local"]
    sender: Address
    recipient: Address
    username: str | None = None
    password: SecretStr | None = None

    @model_validator(mode="after")
    def safe_mail(self):
        if self.mode=="local" and (self.ips!=["127.0.0.1"] or self.username or self.password):
            raise ValueError("plaintext only for local capture")
        if bool(self.username)!=bool(self.password) or (self.username is not None and not self.username):
            raise ValueError("incomplete login")
        if self.username and (not self.username.isascii() or not self.password.get_secret_value().isascii()):
            raise ValueError("unsupported smtp login")
        return self


class Policy(Contract):
    targets: dict[Key,Endpoint] = {}
    mail: dict[Key,Mail] = {}


def load():
    if not CONFIG.exists():
        return Policy()
    try:
        return Policy.model_validate_json(CONFIG.read_bytes())
    except (OSError,ValueError):
        raise Denied from None


def approved(peer, records):
    # 一个未授权的 A/AAAA 就拒绝整次解析。只连接通过校验的数字地址。
    try:
        ips = [address(item[4][0]) for item in records]
    except ValueError:
        raise Denied from None
    if not ips or not set(ips).issubset(peer.ips):
        raise Denied
    return ips[0]


async def request(peer, rid):
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(peer.host,peer.port,type=socket.SOCK_STREAM)
    ip = approved(peer, records)
    sock = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET)
    sock.setblocking(False)
    writer = None
    try:
        await loop.sock_connect(sock,(ip,peer.port))
        if sock.getpeername()[0]!=ip:
            raise Denied
        tls = peer.scheme=="https"
        reader,writer = await asyncio.open_connection(
            sock=sock,limit=16384,ssl=ssl.create_default_context(cafile=peer.ca) if tls else None,
            server_hostname=peer.host if tls else None)
        host = peer.host if peer.port==(443 if tls else 80) else f"{peer.host}:{peer.port}"
        writer.write((f"GET {peer.path} HTTP/1.1\r\nHost: {host}\r\nX-Request-ID: {rid}\r\n"
                      "Accept-Encoding: identity\r\nConnection: close\r\n\r\n").encode("ascii"))
        await writer.drain()
        # 仅解析有限响应头，不跟随重定向、不解压、不保存正文。
        for _ in range(4):
            headers = await reader.readuntil(b"\r\n\r\n")
            match = re.match(rb"HTTP/1\.[01] ([1-5][0-9]{2})(?: |\r\n)",headers)
            if not match:
                raise ValueError
            status = int(match[1])
            if status >= 200:
                return status
        raise ValueError
    finally:
        if writer:
            writer.transport.abort()
        else:
            sock.close()


async def probe(job):
    rule = job["rule"]
    attempts = []
    for _ in range(rule["retries"]+1):
        start = time.perf_counter()
        rid, status = new_id(), None
        try:
            async with asyncio.timeout(rule["timeout_s"]):
                peer = load().targets.get(job["endpoint"])
                if peer is None or peer.identity()!=job["policy"]:
                    raise Denied
                status = await request(peer,rid)
            reason = "redirect" if 300<=status<400 else "ok" if status in rule["codes"] else "http_status"
        except Denied:
            reason = "policy"
        except ssl.SSLError:
            reason = "tls"
        except TimeoutError:
            reason = "timeout"
        except socket.gaierror:
            reason = "dns"
        except OSError:
            reason = "connection"
        except (ValueError,asyncio.IncompleteReadError,asyncio.LimitOverrunError):
            reason = "protocol"
        attempts.append(dict(request_id=rid,status=status,reason=reason,
                             ms=round((time.perf_counter()-start)*1000,2)))
        if reason in ("ok","policy","redirect","tls"):
            break
    return attempts
