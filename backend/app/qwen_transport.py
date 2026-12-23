"""仅供首轮试验使用的北京百炼固定 HTTPS 出口，不受 HTTP 代理、URL 参数或页面控制。"""
import asyncio
import ipaddress
import socket
import ssl
from contextlib import asynccontextmanager

import h11

from .qwen_contract import HOST, PATH, payload


class Blocked(Exception):
    """只携带本地定义的安全提示，禁止拼接网络响应或凭据。"""


def public_addresses(records):
    result = []
    for family, _, _, _, addr in records:
        ip = ipaddress.ip_address(addr[0])
        if (family not in (socket.AF_INET, socket.AF_INET6) or addr[1] != 443
                or not ip.is_global or ip.is_multicast or ip.is_reserved or "%" in addr[0]
                or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise Blocked("DNS 包含非公网或特殊地址。请检查 Fake-IP、代理和 DNS，未发送请求。")
        result.append((family, str(ip)))
    if not result:
        raise Blocked("未解析到公网地址。")
    return sorted(set(result), key=lambda x: x[0] != socket.AF_INET)


@asynccontextmanager
async def connect():
    """逐次验证全部解析结果，直接连数字地址，SNI 与证书按原主机名验证。"""
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
    family, ip = public_addresses(records)[0]
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setblocking(False)
    writer = None
    try:
        await loop.sock_connect(sock, (ip, 443))
        if sock.getpeername()[:2] != (ip, 443):
            raise Blocked("对端与已核验地址不一致。")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_default_certs()
        reader, writer = await asyncio.open_connection(sock=sock, ssl=context, server_hostname=HOST,
                                                        ssl_handshake_timeout=8, limit=32768)
        if writer.get_extra_info("peername")[:2] != (ip, 443):
            raise Blocked("TLS 对端变化。")
        yield reader, writer
    finally:
        if writer:
            writer.transport.abort()
        else:
            sock.close()


async def exchange(reader, writer, key, index, *, expanded=False):
    """单连接仅一次 POST。h11 处理分块边界，另限总传输、响应头和正文。"""
    raw = payload(index, expanded=expanded)
    return await _post(reader,writer,key,raw)


async def _post(reader, writer, key, raw, *, consume=None):
    # 仅模块内已固定的两种协议使用，外层不能传入 URL、请求头或用户消息。
    media = b"text/event-stream" if consume else b"application/json"
    conn = h11.Connection(h11.CLIENT, max_incomplete_event_size=16384)
    headers = [(b"Host", HOST.encode()), (b"Authorization", b"Bearer "+key.encode("ascii")),
               (b"Content-Type", b"application/json"), (b"Accept-Encoding", b"identity"),
               (b"Content-Length", str(len(raw)).encode()), (b"Connection", b"close")]
    writer.write(conn.send(h11.Request(method="POST", target=PATH, headers=headers)))
    writer.write(conn.send(h11.Data(data=raw)))
    writer.write(conn.send(h11.EndOfMessage()))
    await writer.drain()
    body = bytearray()
    received = 0
    while True:
        event = conn.next_event()
        if event is h11.NEED_DATA:
            chunk = await reader.read(8192)
            received += len(chunk)
            if received > 65536:
                raise Blocked("响应超过总传输限制。")
            conn.receive_data(chunk)
        elif isinstance(event, h11.Response):
            if event.status_code != 200:
                raise Blocked(f"供应商 HTTP {event.status_code}，未重试。")
            fields = dict(event.headers)
            if (fields.get(b"content-encoding", b"identity") != b"identity"
                    or fields.get(b"content-type", b"").split(b";")[0].strip().lower() != media):
                raise Blocked("拒绝压缩或响应类型不匹配。")
        elif isinstance(event, h11.Data):
            if consume:
                consume(bytes(event.data))
                continue
            body.extend(event.data)
            if len(body) > 32768:
                raise Blocked("响应正文超过 32 KiB。")
        elif isinstance(event, h11.EndOfMessage):
            return bytes(body)
        else:
            raise Blocked("响应协议不符合预期。")
