"""千问兼容协议的有界增量解码；不连接网络，不处理密钥。"""
import json

from .diagnosis import _unique
from .qwen_contract import MODEL, INPUT_LIMIT, OUTPUT_LIMIT


class Stream:
    """只消费文本增量。收到 stop、完整用量、[DONE] 后才可结算，缺失时保留预占。"""
    def __init__(self):
        self.buf=b""
        self.size=0
        self.stop=False
        self.done=False
        self.usage=None
        self.has_text=False
        self.failed=False
        self.pending=None
        self.identifier=None

    def feed(self, chunk):
        if self.failed:
            raise ValueError("failed_stream")
        try:
            yield from self._frames(chunk)
        except ValueError:
            self.failed=True
            raise

    def _frames(self, chunk):
        self.size+=len(chunk)
        if self.size>32768:
            raise ValueError("stream_limit")
        self.buf+=chunk
        while b"\n" in self.buf:
            line,self.buf=self.buf.split(b"\n",1)
            line=line.removesuffix(b"\r")
            if line.startswith(b":"):
                continue
            if line:
                if self.done or not line.startswith(b"data:") or self.pending is not None:
                    raise ValueError("frame")
                self.pending=line[5:].strip()
                continue
            if self.pending is None:
                continue
            raw,self.pending=self.pending,None
            if raw==b"[DONE]":
                if not self.usage:
                    raise ValueError("usage_required")
                self.done=True
                continue
            try:
                part=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique)
                text=self._part(part)
            except (KeyError,ValueError,TypeError,AttributeError,RecursionError):
                raise ValueError("invalid_chunk") from None
            if text:
                yield text

    def _part(self, part):
        if part["model"]!=MODEL or self.usage or part.get("error") is not None:
            raise ValueError
        ident=part["id"]
        if not isinstance(ident,str) or not 1<=len(ident)<=160 or self.identifier not in (None,ident):
            raise ValueError
        self.identifier=ident
        if part["choices"]==[] and self.stop:
            u=part["usage"]
            a,b,c=(u[k] for k in ("prompt_tokens","completion_tokens","total_tokens"))
            if not all(type(x) is int for x in (a,b,c)) or not (0<a<=INPUT_LIMIT and 0<b<=OUTPUT_LIMIT and a+b==c):
                raise ValueError
            self.usage=(a,b)
            return
        if self.stop or part.get("usage") is not None or not isinstance(part["choices"],list):
            raise ValueError
        choice,=part["choices"]
        delta=choice["delta"]
        if (type(choice["index"]) is not int or choice["index"]!=0 or
                set(delta)-{"role","content"} or delta.get("role","assistant")!="assistant"):
            raise ValueError
        text=delta.get("content","")
        if not isinstance(text,str) or any(not c.isprintable() and c not in "\n\r\t\u3000" for c in text):
            raise ValueError
        self.has_text |= bool(text.strip())
        if choice.get("finish_reason")=="stop" and self.has_text:
            self.stop=True
        elif choice.get("finish_reason") is not None:
            raise ValueError
        return text

    def finish(self):
        if self.failed or self.pending is not None or self.buf or not self.done:
            self.failed=True
            raise ValueError("incomplete_stream")
        return self.usage
