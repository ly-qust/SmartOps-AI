"""仅在明确启用的本机 HTTPS 会话内，用 Windows 离线听写或识别固定短句。"""
import base64
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from fastapi import HTTPException, Request
from pydantic import Field, StrictBool

from .contracts import Contract
from . import sensevoice_worker

PHRASES = ("列出所有进程","查看磁盘使用情况","查看内存使用情况","查看网络监听端口","查看系统运行时间","再查一次")
# 常用口语在本机归一化，页面展示解析后的固定问题，识别原句不会交给模型。
ALIASES = {
    "看看正在运行的进程":"列出所有进程", "列出当前进程":"列出所有进程",
    "硬盘还有多少空间":"查看磁盘使用情况", "磁盘快满了吗":"查看磁盘使用情况",
    "内存还够用吗":"查看内存使用情况", "还有多少可用内存":"查看内存使用情况",
    "哪些端口在监听":"查看网络监听端口", "查看监听端口":"查看网络监听端口",
    "开机多久了":"查看系统运行时间", "系统运行多久了":"查看系统运行时间",
}
_lock = threading.Lock()
_next = 0.0


class Audio(Contract):
    dictation: StrictBool = False
    sensevoice: StrictBool = False
    pcm: str = Field(strict=True,min_length=6400,max_length=512000)


def enabled(request: Request):
    return bool(sys.platform == "win32" and os.getenv("SMARTOPS_LOCAL_SPEECH") == "1"
                and request.client and request.client.host == "127.0.0.1"
                and request.url.scheme == "https" and request.url.hostname == "127.0.0.1"
                and getattr(request.app.state,"ps_selector",None) is None)


def _run(raw, grammar):
    # 脚本只读标准输入，音频绝不进入参数、磁盘或日志。语法只能来自程序内常量。
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    proc = subprocess.run([str(exe),"-NoProfile","-NonInteractive","-File",
                           str(Path(__file__).with_name("speech.ps1")),grammar],
                          input=raw,capture_output=True,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
    index = proc.stdout.strip()
    if proc.returncode:
        raise HTTPException(503,"speech_unavailable")
    return index


def dictate(raw):
    """自由听写仅生成可编辑草稿。低置信度文字也必须由用户核对。"""
    output = _run(raw,"dictate")
    if output in (b"no_match",b"weak"):
        return {"text":None,"reason":output.decode()}
    prefix,_,payload = output.partition(b":")
    try:
        text = base64.b64decode(payload,validate=True).decode("utf-8").strip()
    except ValueError:
        raise HTTPException(503,"speech_unavailable") from None
    if prefix not in (b"text",b"review") or not text or not text.isprintable() or len(text)>160:
        raise HTTPException(503,"speech_unavailable")
    return {"text":text,"review":prefix==b"review"}


def recognize(raw, phrases=PHRASES):
    index = _run(raw,base64.b64encode("|".join(phrases).encode()).decode())
    if index in (b"weak",b"no_match"):
        return index.decode()
    if index not in [str(i).encode() for i in range(len(phrases))]:
        raise HTTPException(503,"speech_unavailable")
    phrase = phrases[int(index)]
    return ALIASES.get(phrase,phrase)


def neural_dictate(raw):
    # 与 Web 进程隔离原生库。每次识别结束或超时即释放录音与模型内存。
    proc=subprocess.run([sys.executable,"-I","-B",sensevoice_worker.__file__],
                        input=raw,capture_output=True,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        text=proc.stdout.decode("utf-8").strip()
    except UnicodeError:
        raise HTTPException(503,"speech_unavailable") from None
    if proc.returncode or len(text)>160 or not text.isprintable():
        raise HTTPException(503,"speech_unavailable")
    if not text:
        return {"text":None,"reason":"no_match"}
    return {"text":text,"review":False}


def transcribe(request, data):
    global _next
    if (not enabled(request) or request.query_params
            or request.headers.get("origin") != "https://"+request.headers["host"]):
        raise HTTPException(403,"speech_disabled")
    if data.sensevoice and (not data.dictation or not sensevoice_worker.installed()):
        raise HTTPException(403,"speech_disabled")
    try:
        raw = base64.b64decode(data.pcm,validate=True)
        if not 4800 <= len(raw) <= (384000 if data.sensevoice else 160000) or len(raw)%2:
            raise ValueError()
    except ValueError:
        raise HTTPException(422,"invalid_audio") from None
    if not _lock.acquire(False):
        raise HTTPException(429,"speech_busy")
    try:
        if time.monotonic() < _next:
            raise HTTPException(429,"speech_busy")
        _next = time.monotonic()+5
        try:
            if data.dictation:
                return neural_dictate(raw) if data.sensevoice else dictate(raw)
            if getattr(request.app.state,"command_model",None) and not getattr(request.app.state,"course",None):
                result = recognize(raw,(*PHRASES,*ALIASES))
            else:
                result = recognize(raw)
            if result in ("weak","no_match"):
                return {"text":None,"reason":result}
            return {"text":result}
        except (OSError,subprocess.TimeoutExpired):
            raise HTTPException(503,"speech_unavailable") from None
    finally:
        _lock.release()
