"""仅在临时 MySQL/回环 HTTPS 中绑定模型。普通运行不读真实凭证和实验账本。"""
import asyncio
import base64
import json
import ssl
import subprocess
from tests.safe_browser import checked_browser
import threading
import time
from contextlib import closing

import httpx
from sqlalchemy import text

from app import database, runtime_reads as runtime, qwen_trial as trial
from app.main import app
from tests.isolated_nginx import api_server, ROOT
from tests.test_snapshot_concurrency import binding
from tests.test_fixed_ps import linux


def synthetic_pcm(*,free=False):
    """Windows 自带中文合成音，只在内存中传递。绝不打开麦克风。"""
    script = """
Add-Type -AssemblyName System.Speech
$s = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'zh-CN' } | Select-Object -First 1
$s.SelectVoice($v.VoiceInfo.Name)
$m = [IO.MemoryStream]::new()
$s.SetOutputToAudioStream($m,[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,16,1))
$s.Speak('列出所有进程')
$s.SetOutputToNull()
[Console]::Write([Convert]::ToBase64String($m.ToArray()))
"""
    if free:
        script=script.replace("列出所有进程","今天天气很好我们去公园散步")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    return subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-EncodedCommand",encoded],
                          capture_output=True,check=True,timeout=10).stdout.decode("ascii")


class Selector:
    def __init__(self, target, live):
        self.target = target
        self.mode = "qwen" if live else "fixture"
        self.lock = threading.Lock()
        self.used = False
        self.key = None

    def select(self):
        with self.lock:
            if self.used:
                return None
            self.used = True
            if self.mode == "fixture":
                return trial.PS_TOOL
            try:
                with closing(trial.ledger(trial.ROOT,existing=True)) as db:
                    return asyncio.run(trial.web_ps(db,self.key))
            finally:
                self.key = None


def test_web_ps(isolated_mysql, monkeypatch, tmp_path, request):
    if isolated_mysql is None or database.DB_PORT == 13306:
        raise RuntimeError("isolated MySQL required")
    live = request.config.getoption("--web-ps-live")
    monkeypatch.syspath_prepend(str(ROOT/"agent"))
    from smartops_agent import runtime_reader
    monkeypatch.setattr(runtime_reader.fixed_ps,"collect",linux)
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"runtime.json")
    with api_server(monkeypatch) as (url,account):
        with isolated_mysql.begin() as db:
            uid = db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
            aid,hid,credentials = binding(db)
            host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
            agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
        source = dict(host_id=host,agent_id=agent,readers=[uid])
        local = not live and request.config.getoption("--web-ps-local")
        kinds = list(runtime.COMMANDS) if local else [runtime.PS]
        runtime.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
            dict(source,operation=k) for k in kinds if k != runtime.PS])))
        selector = Selector((uid,host),live)
        def cleanup():
            selector.key = None
            if getattr(app.state,"ps_selector",None) is selector:
                del app.state.ps_selector
        request.addfinalizer(cleanup)
        if live:
            with closing(trial.ledger(trial.ROOT,readonly=True)) as db:
                trial.check_web_ps(db)
            asyncio.run(trial.run("Check"))
            print("本人授权第 4 次 Web 实验。浏览器自动发送固定题，预占 0.0125952 元。")
            selector.key = trial.read_key()
        if live or not request.config.getoption("--web-ps-local"):
            app.state.ps_selector = selector
        else:
            selector.mode = "local"
            monkeypatch.setenv("SMARTOPS_LOCAL_SPEECH","1")
        tls = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
        identity = {"token":credentials["Authorization"].split()[1]}
        def browser():
            return checked_browser("commands",
                input=json.dumps(dict(account,url=url,host=host,mode=selector.mode,pcm=synthetic_pcm() if local else None,free_pcm=synthetic_pcm(free=True) if local else None)).encode(),
                timeout=80)
        from concurrent.futures import ThreadPoolExecutor
        with httpx.Client(base_url=url+"/api/v1/",verify=tls,trust_env=False) as reader, ThreadPoolExecutor(1) as pool:
            task = pool.submit(browser)
            while not task.done():
                for kind in kinds:
                    if task.done() or runtime_reader.poll(reader,identity,kind,[kind]):
                        break
                time.sleep(.4)
            task.result()
        assert selector.used == (selector.mode != "local")
