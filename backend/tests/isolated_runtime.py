"""仅临时库、回环 TLS 和镜像网络 WSL2。Linux 读取器的测试身份只经匿名管道传入。"""
from concurrent.futures import ThreadPoolExecutor
import json
import ssl
import subprocess

import httpx
from sqlalchemy import text

from app import database, runtime_reads
from tests.isolated_nginx import ROOT, api_server

UNITS = ["systemd-journald.service","smartops-absent-test.service"]
SCRIPT = r"""
import ctypes,json,os,sys,time,subprocess
from pathlib import Path
from smartops_agent.transport import client
from smartops_agent.runtime_reader import poll
opts=json.load(sys.stdin)
assert os.geteuid()!=0
# 只给本次测试子进程设置独立短名称，避免读取其他项目中的 Python 进程。
assert ctypes.CDLL(None).prctl(15,b'smartops-lab',0,0,0)==0
assert Path('/proc/self/comm').read_text().strip()=='smartops-lab'
assert subprocess.check_output(['ps','-o','comm=','-p',str(os.getpid())],text=True).strip()=='smartops-lab'
assert subprocess.check_output(['/usr/bin/systemctl','is-active',opts['units'][0]],text=True).strip()=='active'
with client(opts['url'],'../.local/tls/ca.pem') as http:
    pending={'processes.list':['smartops-lab'],'services.status':opts['units']}
    end=time.monotonic()+32
    while pending and time.monotonic()<end:
        for kind,allowed in list(pending.items()):
            if poll(http,opts['identity'],kind,allowed):
                del pending[kind]
        time.sleep(.25)
    assert not pending
print(os.getpid())
"""


def linux_reader(data):
    result = subprocess.run(["wsl.exe","-d","Ubantu2","--exec","../.local/agent-linux/bin/python",
                             "-B","-c",SCRIPT],cwd=ROOT/"agent",input=json.dumps(data).encode(),
                            capture_output=True,timeout=50)
    if result.returncode:
        # 禁止把带上下文的命令、回传正文或凭证写入失败报告。
        for code in ("ConnectError","SSLError","HTTPStatusError","ReadTimeout","AssertionError","SyntaxError"):
            if code.encode() in result.stderr:
                raise RuntimeError("Linux reader: "+code)
        raise RuntimeError("Linux reader failed")
    return int(result.stdout)


def test_runtime_live(isolated_mysql,monkeypatch,tmp_path):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    monkeypatch.setattr(runtime_reads,"CONFIG",tmp_path/"runtime.json")
    with api_server(monkeypatch) as (url,account):
        opts=dict(base_url=url+"/api/v1/",trust_env=False,
                  verify=ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem")))
        with httpx.Client(**opts,headers={"Origin":url}) as web,httpx.Client(**opts) as agent:
            web.headers["X-CSRF-Token"]=web.post("session",json=account).raise_for_status().json()["csrf"]
            host=web.post("hosts",json=dict(name="Linux Lab",scope="wsl2")).raise_for_status().json()["id"]
            ticket=web.post(f"hosts/{host}/enrollments").raise_for_status().json()["enrollment"]
            identity=agent.post("agents/register",headers={"Authorization":"Enrollment "+ticket},
                json=dict(hostname="runtime-lab",os="Linux",version="0.1.0")).raise_for_status().json()
            with isolated_mysql.connect() as db:
                uid=db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
            cfg=dict(host_id=host,agent_id=identity["agent_id"],readers=[uid])
            runtime_reads.CONFIG.write_text(json.dumps(dict(processes=[dict(cfg,ids=["smartops-lab"])],
                                                            services=[dict(cfg,ids=UNITS)])))
            with ThreadPoolExecutor(max_workers=1) as pool:
                task=pool.submit(linux_reader,dict(url=url,identity=identity,units=UNITS))
                edge=subprocess.run(["node","e2e/runtime.cjs"],cwd=ROOT/"frontend",
                    input=json.dumps(dict(url=url,host=host,**account)).encode(),timeout=55,capture_output=True)
                pid=task.result()
                if edge.returncode:
                    raise RuntimeError(edge.stderr.decode("utf8",errors="replace")[:250])
                assert int(edge.stdout)==pid
            with isolated_mysql.connect() as db:
                rows=db.execute(text("SELECT kind,state,claims FROM runtime_reads ORDER BY kind")).all()
                assert rows==[("processes.list","succeeded",1),("services.status","succeeded",1)]
