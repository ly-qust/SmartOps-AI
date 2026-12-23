"""限隔离体验。模型仅在 Python 内调用，浏览器私有管道只接受固定进度，不接受问题。"""
import asyncio
from contextlib import closing
import json
from threading import Lock
import time

from app import course_run as run, qwen_trial as trial
from app.course_tools import COMMANDS
from app.qwen_transport import Blocked


class Session:
    def __init__(self, uid, host, key):
        self.uid, self.host, self.key = uid, host, key
        self.live = key is not None
        self.label = "千问 · 固定合成题 · 本机执行" if self.live else "模拟模型 · 不外发 · 本机执行"
        self.lock = Lock()
        self.sid = None
        self.voice_generation = 0
        self.recognized = 0
        self.armed = 0
        self.finished = 0
        self.failed = False
        self.history = []

    def bind(self,user):
        with self.lock:
            if user.id==self.uid and self.sid is None:
                self.sid = user.sid
            return self.accepts(user,self.host)

    def accepts(self,user,host):
        return self.sid is not None and (user.id,user.sid,host)==(self.uid,self.sid,self.host)

    def begin_voice(self,user):
        with self.lock:
            if self.accepts(user,self.host) and self.armed==8 and not self.failed:
                self.recognized = 0
                self.voice_generation += 1
                return self.voice_generation
        return None

    def voice(self,user,generation):
        with self.lock:
            if (generation and generation==self.voice_generation and self.accepts(user,self.host)
                    and self.armed==8 and not self.failed):
                self.recognized = time.monotonic()+60

    def _invoke(self,n,emit):
        # 调用前上锁消费本题。任何例外使本进程不可继续，绝不切到模拟。
        self.failed = True
        if self.live:
            with closing(trial.ledger(trial.ROOT,existing=True)) as db:
                selected = asyncio.run(run.request(db,self.history,n,self.key,emit))
        else:
            from tests.test_qwen_trial import response
            from tests.test_course_stream import FIRST,LAST,USAGE,DONE
            if n==7:
                stream = run.Stream()
                for fragment in (FIRST,LAST,USAGE,DONE):
                    for delta in stream.feed(fragment):
                        emit(delta)
                stream.finish()
                selected = ()
            else:
                names = run.c.CASES[15][1] if n==6 else (COMMANDS[self.operation(n)][0],)
                reply = response(names[0])
                calls = reply["choices"][0]["message"]["tool_calls"]
                for name in names[1:]:
                    calls.extend(response(name)["choices"][0]["message"]["tool_calls"])
                result = run.parse(n,json.dumps(reply).encode())
                if result.state!="match":
                    raise Blocked("模拟提议失败。")
                selected = result.selected
        self.finished, self.failed = n, False
        if n==8:
            self.key = None
        return selected

    @staticmethod
    def operation(n):
        return "commands."+run.OPERATIONS[n]+".v1"

    def command(self,user,host,kind,question):
        if not self.lock.acquire(False):
            return False
        try:
            n = self.armed
            if (self.failed or not self.accepts(user,host) or n not in (1,2,4,5,8)
                    or self.finished!=n-1 or self.operation(n)!=kind
                    or question!=COMMANDS[kind][1].removesuffix("。")
                    or (n==8 and time.monotonic()>=self.recognized)):
                return False
            self.armed = self.recognized = 0
            return self._invoke(n,None)==(COMMANDS[kind][0],)
        except Exception:
            self.key = None
            print("命令提议中止，请核对本次账本状态，禁止重试。",flush=True)
            return False
        finally:
            self.lock.release()

    def interact(self,browser,payload):
        def send(**data):
            browser.stdin.write(json.dumps(data).encode()+b"\n")
            browser.stdin.flush()

        try:
            params = json.loads(payload)
            if not self.live:
                from tests.isolated_web_ps import synthetic_pcm
                params["pcm"] = synthetic_pcm()
            send(**params)
            for n in range(1,9):
                if browser.stdout.readline(8)!=f"{n}\n".encode():
                    raise Blocked("页面中断。")
                with self.lock:
                    if self.failed or self.finished!=n-1 or self.sid is None:
                        raise Blocked("进度不匹配。")
                    if n in (3,6,7):
                        names = self._invoke(n,lambda delta:send(delta=delta))
                    else:
                        self.armed = n
                        names = ()
                    send(ready=n,names=names)
                if n==8 and self.live:
                    print("请在 Edge 选择 Windows 离线输入，说“列出所有进程”，核对后确认发送。",flush=True)
            if browser.stdout.readline(16)!=b"complete\n" or self.failed or self.finished!=8:
                raise Blocked("未完成全部页面验证。")
            print(self.label,"已核对页面结果。诊断引用及结论请人工复核。",flush=True)
            browser.wait()
            return None,browser.stderr.read()
        finally:
            self.key = None
