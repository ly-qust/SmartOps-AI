"""只使用本次隔离 MySQL 的完整 ID，WSL 导出后经回环 TLS、Edge 验证。"""
import json
import re
import ssl
import subprocess
from threading import Event, Thread
from sqlalchemy import text
import httpx

from app import containers, database
from tests.conftest import TEST_CONTAINER, docker
from tests.isolated_nginx import ROOT, api_server


def test_container_live(request, isolated_mysql, tmp_path, monkeypatch):
    assert isolated_mysql is not None and database.DB_PORT != 13306
    from agent.smartops_agent import container_reader
    # Windows 临时目录没有 Linux UID 和模式位。只在夹具中替代属主检查。
    monkeypatch.setattr(container_reader,"trusted",lambda folder, _: folder == tmp_path)
    cid = request.config.stash[TEST_CONTAINER]
    assert re.fullmatch("[a-f0-9]{64}",cid)
    assert docker("inspect","--format",'{{index .Config.Labels "smartops.test"}}',cid) == "concurrency"
    # 不输出完整 inspect，不访问其他容器。仅导出已过滤的数据到隔离目录。
    program = "import sys,json;from deploy.container_export import collect;print(json.dumps(collect([sys.argv[1]])))"
    result = subprocess.run(["wsl.exe","-d","Ubantu2","--exec","python3","-B","-c",program,cid],
                            cwd=ROOT,capture_output=True,timeout=20,check=True)
    export = json.loads(result.stdout)
    assert export["status"] == "ok" and len(export["items"]) == 1
    item = export["items"][0]
    assert item["id"] == cid and item["state"] == "running"
    assert item["memory_limit"] == 2**30 and item["sample"]["memory"] > 0
    assert item["sample"]["cpu"] is not None and item["sample"]["rx"] is not None
    assert item["ports"] and item["networks"] and "tmpfs /var/lib/mysql rw" in item["mounts"]
    assert item["image"].startswith("mysql:8.4")
    assert docker("inspect","--format","{{.Image}}",cid) == item["digest"]
    assert docker("inspect","--format","{{.Name}}",cid) == "/"+item["name"]
    assert docker("inspect","--format","{{.State.Status}}",cid) == item["state"]
    assert int(docker("inspect","--format","{{.HostConfig.Memory}}",cid)) == item["memory_limit"]
    assert docker("port",cid,"3306/tcp").split(":")[-1]+" → 3306/tcp" in item["ports"]
    assert item["networks"] == ["bridge"]
    assert all(s not in result.stdout for s in (b"MYSQL_",b"Source",b"/run/desktop",b"Config"))
    (tmp_path/"containers.json").write_bytes(result.stdout)
    monkeypatch.setattr(containers,"CONFIG",tmp_path/"sources.json")
    with api_server(monkeypatch) as (url,account):
        opts = dict(base_url=url+"/api/v1/",verify=ssl.create_default_context(
            cafile=str(database.PRIVATE/"tls/ca.pem")),trust_env=False)
        with httpx.Client(**opts,headers={"Origin":url}) as web, httpx.Client(**opts) as agent:
            web.headers["X-CSRF-Token"] = web.post("session",json=account).raise_for_status().json()["csrf"]
            host = web.post("hosts",json=dict(name="Docker Lab",scope="vm")).raise_for_status().json()["id"]
            ticket = web.post(f"hosts/{host}/enrollments").raise_for_status().json()["enrollment"]
            identity = agent.post("agents/register",headers={"Authorization":"Enrollment "+ticket},
                json=dict(hostname="container-lab",os="Linux",version="0.1.0")).raise_for_status().json()
            with isolated_mysql.connect() as db:
                uid=db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
            source = dict(host_id=host,agent_id=identity["agent_id"],readers=[uid],ids=[cid])
            containers.CONFIG.write_text(json.dumps(dict(sources=[source])))
            stop = Event()
            errors = []
            def reader():
                count = 0
                try:
                    while not stop.wait(.25):
                        if container_reader.poll(agent,identity,tmp_path):
                            count += 1
                            # 两次真实快照后注入读取故障，验证不将读取错误渲染成空清单。
                            if count in (2,3,4):
                                status = {2:"restricted",3:"unavailable",4:"ok"}[count]
                                (tmp_path/"containers.json").write_text(json.dumps(
                                    dict(export,items=[],status=status)),encoding="utf8")
                except Exception as exc:
                    errors.append(type(exc).__name__)
            thread = Thread(target=reader)
            thread.start()
            try:
                data = dict(url=url,**account,host=host,name=item["name"],cid=cid)
                subprocess.run(["node","e2e/containers.cjs"],cwd=ROOT/"frontend",check=True,
                               input=json.dumps(data).encode(),timeout=60)
            finally:
                stop.set()
                thread.join(10)
                assert not errors and not thread.is_alive()
