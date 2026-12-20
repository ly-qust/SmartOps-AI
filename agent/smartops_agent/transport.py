"""Single-host HTTPS sender, no command execution or inbound listeners."""
# 从文件末尾的 launch() 开始读：准备环境与身份 → 创建 Reporter → run() 启动工作线程。
# 快照路径：主线程 snapshot() → enqueue() → pending 队列 → send_loop() → post()。
# 心跳路径：heartbeat_loop() → save() → post()，不经过快照队列。
import json
import logging
import os
import queue
import ssl
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx

from .delivery import Delivery, valid_receipt
from .pending import SnapshotQueue
from .sampler import Sampler, inventory, timestamp

log = logging.getLogger("smartops.agent")


# 只连接指定 HTTPS 站点，使用给定 CA 验证服务端。禁用环境代理与自动重定向，限制凭证发送目标。
def client(url, ca):
    target = httpx.URL(url)
    if target.scheme != "https" or not target.host or target.userinfo or target.raw_path != b"/":
        raise ValueError("expected HTTPS origin")
    return httpx.Client(base_url=url + "/api/v1/", trust_env=False, follow_redirects=False,
                        verify=ssl.create_default_context(cafile=ca),
                        timeout=httpx.Timeout(5.0, connect=3.0))


# 注册与心跳共用此函数。先同步私有临时文件，再原子替换并同步目录，降低中断后身份文件不完整的风险。
def save(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# 首次接入用一次性凭证换取设备身份，拒绝覆盖已有身份。注册失败向启动入口抛出异常。
def register(http, ticket, path, url):
    if path.exists():
        raise ValueError("state exists")
    response = http.post("agents/register", headers={"Authorization": "Enrollment " + ticket},
                         json=inventory())
    if response.status_code != 201:
        raise ValueError(f"registration failed ({response.status_code})")
    state = response.json()
    state.update(seq=0, url=url)
    save(path, state)
    log.info("registered scope=%s interval=%ss", state["scope"], state["interval_s"])


# 一次运行共用一个 Reporter。三个线程共用 HTTP 客户端和停止信号，主线程与发送线程通过 pending 传递快照。
class Reporter:
    def __init__(self, http, path):
        self.path = path
        self.state = json.loads(path.read_text(encoding="utf-8"))
        self.interval = self.state["interval_s"]
        self.http = http
        self.headers = {"Authorization": "Bearer " + self.state["token"]}
        self.stop = threading.Event()
        self.fatal = False
        self.pending = SnapshotQueue(maxsize=20)
        self.delivery = Delivery()
        # 每次启动更换运行标识，心跳序号则从本地身份文件延续。
        self.run_id = str(uuid4())

    # 保留响应供快照核对回执。传输异常没有响应，无法据此确定服务端是否已写入。
    def post(self, endpoint, data):
        try:
            result = self.http.post("agent/" + endpoint, json=data, headers=self.headers)
        except httpx.TransportError as exc:
            log.warning("%s %s", endpoint, type(exc).__name__)
            return None, 0
        status = result.status_code
        # 身份或权限被拒时通知所有循环退出，避免继续用失效凭证重试。
        if status in (401, 403):
            log.error("credential rejected; stopping")
            self.fatal = True
            self.stop.set()
        if status >= 400:
            log.warning("%s status=%d", endpoint, status)
        delay = result.headers.get("Retry-After", "")
        return result, min(600, int(delay)) if delay.isdigit() and len(delay) < 6 else 0

    # 心跳线程先保存递增序号再发送。即使进程在发送后退出，重启也可避免复用已发序号。
    def heartbeat_loop(self):
        while not self.stop.is_set():
            self.state["seq"] += 1
            save(self.path, self.state)
            response, wait = self.post("heartbeats", dict(seq=self.state["seq"], run_id=self.run_id,
                                                          sent_at=timestamp()))
            status = response.status_code if response is not None else 0
            log.info("heartbeat seq=%d status=%d", self.state["seq"], status)
            if status == 409:
                self.fatal = True
                self.stop.set()
            self.stop.wait(max(15, wait))

    # 主线程非阻塞入队，随快照记录单调时间，供发送线程判断积压时长。
    def enqueue(self, point):
        self.delivery.sampled += 1
        displaced = self.pending.put_latest((time.monotonic(), point))
        if displaced is not None:
            log.warning("snapshot dropped reason=queue_full batch=%s", displaced[1]["batch_id"])

    # 发送线程每次取出一批，在重试循环内复用同一份数据。出队后不会自动放回。
    def send_loop(self):
        while not self.stop.is_set():
            try:
                # 限时等待让空队列中的消费者也能定期检查停止信号。
                created, point = self.pending.get(timeout=0.25)
            except queue.Empty:
                continue
            self.send_snapshot(created, point)

    def unconfirmed(self, point, reason, uncertain):
        self.delivery.miss(reason, uncertain)
        log.warning("snapshot %s reason=%s batch=%s", "unknown" if uncertain else "dropped",
                    reason, point["batch_id"])

    def send_snapshot(self, created, point):
        # 一次应答丢失后，即使下一次明确被拒，也不能排除上一请求已写入。
        uncertain = False
        for attempt in range(4):
            if self.stop.is_set():
                return self.unconfirmed(point, "shutdown", uncertain)
            if time.monotonic() - created > 600:
                return self.unconfirmed(point, "expired", uncertain)
            self.delivery.attempts += 1
            try:
                response, wait = self.post("snapshots", point)
            except Exception:
                self.unconfirmed(point, "send_error", True)
                raise
            status = response.status_code if response is not None else 0
            if status in (200, 201):
                if not valid_receipt(response, point["batch_id"]):
                    return self.unconfirmed(point, "invalid_ack", True)
                self.delivery.confirmed += 1
                if status == 200:
                    self.delivery.duplicates += 1
                log.info("snapshot batch=%s status=%d", point["batch_id"], status)
                return
            refused = status in (400, 401, 403, 404, 409, 413, 422, 429)
            uncertain = uncertain or not refused
            if status not in (0, 429, 500, 502, 503, 504):
                return self.unconfirmed(point, "rejected" if refused else "unexpected_status", uncertain)
            if attempt < 3 or wait:
                self.stop.wait(max(2**attempt, wait))
        self.unconfirmed(point, "retry_exhausted", uncertain)

    # 两个工作线程的统一入口。捕获未处理异常并通知其他线程退出，避免单个线程静默停止。
    def worker(self, fn):
        try:
            fn()
        except Exception as exc:
            log.error("worker stopped (%s)", type(exc).__name__)
            self.fatal = True
            self.stop.set()

    def finish(self, interrupted=False):
        # 两个工作线程已停止。待发快照从未出队，逐批登记，退出时不发新请求。
        while True:
            try:
                _, point = self.pending.get(timeout=0)
            except queue.Empty:
                break
            self.unconfirmed(point, "shutdown", False)
        if self.pending.overflow_drops:
            self.delivery.miss("queue_full", False, self.pending.overflow_drops)
        code = 130 if interrupted else self.delivery.exit_code(self.fatal)
        log.info("delivery %s", json.dumps({**vars(self.delivery), "exit_code": code}, sort_keys=True))
        return code

    # duration 为运行秒数。原有主线程执行采样，另外启动心跳和发送线程。
    def run(self, duration):
        sampler = Sampler()
        threads = [threading.Thread(target=self.worker, args=(fn,))
                   for fn in (self.heartbeat_loop, self.send_loop)]
        interrupted = False
        try:
            for thread in threads:
                thread.start()
            until = time.monotonic()+duration
            while time.monotonic()<until and not self.stop.is_set():
                self.enqueue(sampler.snapshot(self.interval))
                # 按剩余运行时间限制等待长度。相比 sleep，收到停止信号可提前结束等待。
                self.stop.wait(max(0, min(self.interval, until-time.monotonic())))
        except KeyboardInterrupt:
            interrupted = True
        except Exception:
            self.fatal = True
            raise
        finally:
            self.stop.set()
            for thread in threads:
                if thread.ident is not None:
                    thread.join()
            code = self.finish(interrupted)
        return code


# 由 main() 的上报分支调用。校验状态目录、准备客户端和身份，最终把 run() 的退出码交还入口。
def launch(directory, url, ca, ticket, duration, rotation=None):
    # 仅真实 Linux 启动路径需要文件锁，离线回执测试不访问身份目录。
    import fcntl

    folder = Path(directory).resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.stat().st_mode & 0o077 or folder.stat().st_uid != os.getuid():
        raise ValueError("state directory must be private")
    path = folder / "identity.json"
    with (folder / "lock").open("a") as lock, client(url, ca) as http:
        # 同一状态目录只允许一个遵守此锁的进程运行。争用时立即失败，文件关闭时释放锁。
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if ticket:
            register(http, ticket, path, url)
        reporter = Reporter(http, path)
        # 复用身份时核对注册站点，避免把原设备凭证发给改配后的其他站点。
        if reporter.state["url"] != url:
            raise ValueError("origin changed")
        if rotation:
            reply = http.post("agent/rotate", headers=reporter.headers, json={"ticket": rotation})
            reply.raise_for_status()
            reporter.state["token"] = reply.json()["token"]
            save(path, reporter.state)
            reporter = Reporter(http, path)
        return reporter.run(duration)
