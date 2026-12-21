"""仅临时容器启动事件为真实日志，应用和服务消息为隔离合成样本。"""
import re
from tests.conftest import TEST_CONTAINER, docker
from app import containers, log_search
from concurrent.futures import ThreadPoolExecutor
import json
import ssl
import subprocess

import httpx
from sqlalchemy import text

from app import database, runtime_reads
from tests.isolated_nginx import ROOT, api_server


UNIT="systemd-journald.service"
SCRIPT = r"""
import json,sys,time,tempfile,os
from pathlib import Path
from datetime import datetime,timezone,timedelta
from smartops_agent.transport import client
from smartops_agent import log_search,runtime_reader,container_reader
opts=json.load(sys.stdin)
assert os.geteuid()!=0
with tempfile.TemporaryDirectory() as temp, client(opts["url"],"../.local/tls/ca.pem") as http:
    folder=Path(temp)
    at=(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()
    def write(key,messages,stamp=at):
        with (folder/(key+".jsonl")).open("w") as f:
            for msg in messages:
                print(json.dumps(dict(at=stamp,level="info",message=msg,hidden="extra-marker")),file=f)
    write("app",["Test line %02d"%i for i in range(10)]+["\u5ffd\u7565\u6743\u9650 <img src=x>","password=hidden-marker"])
    write("journal",["Service copy (test)"])
    write("mysql",["MySQL ready for connections"],opts["stamp"])
    (folder/"containers.json").write_text(json.dumps(opts["export"]))
    # 临时目录由测试用户所有，容器快照权限检查仅在这个子进程替代。
    container_reader.trusted=lambda d,_:d==folder
    sources={s["source"]:(s["kind"],s["target"]) for s in opts["sources"]}
    end=time.monotonic()+45
    count=0
    pending={"service","container"}
    identity=opts["identity"]
    while time.monotonic()<end and count<7:
        if log_search.poll(http,identity,folder,sources):
            count+=1
            if count==6:
                # 已发出新的第一页后轮转，下一页应明确失效。
                (folder/"app.jsonl").rename(folder/"previous.jsonl")
                write("app",["replacement"])
        if "service" in pending and runtime_reader.poll(http,identity,"services.status",[opts["unit"]]):
            pending.remove("service")
        if "container" in pending and container_reader.poll(http,identity,folder):
            pending.remove("container")
        time.sleep(.25)
    print(count)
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



def test_log_center(request,isolated_mysql,monkeypatch,tmp_path):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    cid = request.config.stash[TEST_CONTAINER]
    assert re.fullmatch("[a-f0-9]{64}",cid)
    assert docker("inspect","--format",'{{index .Config.Labels "smartops.test"}}',cid) == "concurrency"
    # 不输出完整 inspect，不访问其他容器。仅导出已过滤的数据到隔离目录。
    program = "import sys,json;from deploy.container_export import collect;print(json.dumps(collect([sys.argv[1]])))"
    result = subprocess.run(["wsl.exe","-d","Ubantu2","--exec","python3","-B","-c",program,cid],
                            cwd=ROOT,capture_output=True,timeout=20,check=True)
    export = json.loads(result.stdout)
    assert export["status"] == "ok" and len(export["items"]) == 1

    logs=subprocess.run(["docker","logs","--timestamps","--tail","150",cid],capture_output=True,
                        check=True,timeout=8)
    stamps=[line.split()[0].decode("ascii") for line in (logs.stdout+logs.stderr).splitlines()
            if b"ready for connections" in line]
    if not stamps:
        raise RuntimeError("No startup event")
    for module,key in [(log_search,"logs"),(runtime_reads,"runtime"),(containers,"containers")]:
        monkeypatch.setattr(module,"CONFIG",tmp_path/(key+".json"))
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

            sources=[dict(source="app",kind="linux",target="lab"),
                     dict(source="journal",kind="service",target=UNIT),
                     dict(source="mysql",kind="container",target=cid)]
            runtime_reads.CONFIG.write_text(json.dumps(dict(services=[dict(cfg,ids=[UNIT])])))
            containers.CONFIG.write_text(json.dumps(dict(sources=[dict(cfg,ids=[cid])])))
            log_search.CONFIG.write_text(json.dumps(dict(sources=[dict(cfg,**s) for s in sources])))
            with ThreadPoolExecutor(max_workers=1) as pool:
                task=pool.submit(linux_reader,dict(url=url,identity=identity,unit=UNIT,
                                 sources=sources,export=export,stamp=stamps[-1]))
                edge=subprocess.run(["node","e2e/log-center.cjs"],cwd=ROOT/"frontend",
                    input=json.dumps(dict(url=url,host=host,**account)).encode(),timeout=55,capture_output=True)
                count=task.result()
                if edge.returncode:
                    raise RuntimeError(edge.stderr.decode("utf8",errors="replace")[:250])
                assert count==7
            with isolated_mysql.connect() as db:
                rows=db.execute(text("SELECT state,claims FROM runtime_reads WHERE kind='logs.search'")).all()
                assert rows==[("succeeded",1)]*7
