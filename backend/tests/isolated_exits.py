"""独立临时容器自行退出。先验无人值守提交和重放，再启动 Edge。"""
import time
from datetime import timedelta
from app.security import stamp, utc
from app import exits
import re
from tests.conftest import TEST_CONTAINER, docker
from app import containers, log_search
from concurrent.futures import ThreadPoolExecutor
import json
import ssl
import subprocess

import httpx
from sqlalchemy import text

from app import database
from tests.isolated_nginx import ROOT, api_server



SCRIPT = r"""
import json,sys,time,tempfile,os
from pathlib import Path
from smartops_agent.transport import client
from smartops_agent import exit_reader,log_search
opts=json.load(sys.stdin)
assert os.geteuid()!=0
with tempfile.TemporaryDirectory() as temp, client(opts["url"],"../.local/tls/ca.pem") as http:
    folder=Path(temp)
    cid=opts["cid"]
    if "export" in opts:
        # WSL 临时目录属当前测试账号，仅替代 root 属主校验。正式入口另拒绝 docker 组。
        exit_reader.trusted=lambda d,_:d==folder
        (folder/"exits.json").write_text(json.dumps(opts["export"]))
        assert exit_reader.send(http,opts["identity"],folder,[cid])==1
        assert exit_reader.send(http,opts["identity"],folder,[cid])==0
        print(1)
    else:
        with (folder/"lab.jsonl").open("w") as out:
            print(json.dumps(dict(at=opts["at"],level="error",message="Exit lab: missing input")),file=out)
        for _ in range(100):
            if log_search.poll(http,opts["identity"],folder,{"lab":("container",cid)}):
                print(1)
                break
            time.sleep(.25)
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




def test_exit_live(request,isolated_mysql,monkeypatch,tmp_path):
    assert isolated_mysql is not None and database.DB_PORT!=13306
    mysql=request.config.stash[TEST_CONTAINER]
    assert docker("inspect","--format",'{{index .Config.Labels "smartops.test"}}',mysql)=="concurrency"
    image=docker("inspect","--format","{{.Image}}",mysql)
    assert re.fullmatch("sha256:[a-f0-9]{64}",image)
    for module,key in [(log_search,"logs"),(exits,"exits"),(containers,"containers")]:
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


            cid=docker("create","--rm","--network","none","--read-only","--cap-drop","ALL",
                       "--user","65534","--memory","64m","--pids-limit","16","--label","smartops.test=exit",
                       "--entrypoint","/bin/ls",image,"/smartops-missing-input")
            assert re.fullmatch("[a-f0-9]{64}",cid)
            containers.CONFIG.write_text(json.dumps(dict(sources=[dict(cfg,ids=[cid])])))
            exits.CONFIG.write_text(json.dumps(dict(rules=[dict(host_id=host,agent_id=identity["agent_id"],
                id=cid,since=stamp(utc()-timedelta(seconds=5)),expected=True)])))
            log_search.CONFIG.write_text(json.dumps(dict(sources=[dict(cfg,source="lab",kind="container",target=cid)])))
            run=subprocess.run(["docker","start","--attach",cid],capture_output=True,timeout=20)
            assert run.returncode==2 and b"smartops-missing-input" in run.stderr
            time.sleep(2)
            program="import sys,json;from deploy.exit_export import collect;print(json.dumps(collect([sys.argv[1]])))"
            result=subprocess.run(["wsl.exe","-d","Ubantu2","--exec","python3","-B","-c",program,cid],
                                  cwd=ROOT,capture_output=True,timeout=15,check=True)
            export=json.loads(result.stdout)
            assert export["status"]=="ok" and len(export["events"])==1
            event=export["events"][0]
            assert event["exit_code"]==run.returncode and event["operation"]=="start"
            data=dict(url=url,identity=identity,cid=cid)
            assert linux_reader(dict(data,export=export))==1
            with isolated_mysql.connect() as db:
                assert db.execute(text("SELECT container_id,died_ns,verdict FROM container_exits")).all()==[
                    (cid,event["died_ns"],"unexpected")]
            at=stamp(exits.instant(event["died_ns"]))
            with ThreadPoolExecutor(max_workers=1) as pool:
                task=pool.submit(linux_reader,dict(data,at=at))
                edge=subprocess.run(["node","e2e/exits.cjs"],cwd=ROOT/"frontend",
                    input=json.dumps(dict(url=url,host=host,cid=cid,at=at,**account)).encode(),timeout=45,capture_output=True)
                assert task.result()==1
                if edge.returncode:
                    raise RuntimeError(edge.stderr.decode("utf8",errors="replace")[:250])
