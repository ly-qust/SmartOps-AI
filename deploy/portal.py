"""本机持久工作台。浏览器自行登录，服务生命周期只由启动终端控制。"""
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
if __name__=="__main__":
    sys.path[:0]=[str(ROOT/p) for p in ("backend","agent",".")]

import asyncio
import getpass
import json
import os
import ssl
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import ThreadingHTTPServer

import httpx
import uvicorn
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import database, identity, security, runtime_reads, log_reads
from app.main import app
from deploy.accept_db import HOME,instance,require
from tests.isolated_evidence import Entry,sample
from tests.isolated_experience import monitor_site
from tests.test_sites import server
from tests.test_fixed_ps import linux

URL="https://127.0.0.1:18443"
LOGIN="ops-local"


def initialize():
    """显式创建本机测试管理员。仅为此新身份登记当前实验机的固定读取器。"""
    require(sys.stdin.isatty() and sys.stdin is sys.__stdin__)
    session=json.loads((HOME/"session.json").read_bytes())
    sources=[]
    for file,schema in ((runtime_reads.CONFIG,runtime_reads.RuntimeSources),(log_reads.CONFIG,log_reads.Source)):
        require(file.resolve()==HOME/file.name)
        cfg=json.loads(file.read_bytes())
        schema.model_validate_json(json.dumps(cfg))
        rows=cfg["ps_readers"]+cfg["command_readers"] if file==runtime_reads.CONFIG else [cfg]
        for row in rows:
            require(row["host_id"]==session["host"] and row["agent_id"]==session["state"]["agent_id"])
            require(len(row["readers"])<100)
        sources.append((file,cfg,rows))
    # 使用独立实例文件和已核对的库，拒绝将其他主机加入本地管理员范围。
    with database.app_engine().connect() as db:
        database.verify_instance(db)
        require(db.scalar(text("""SELECT COUNT(*) FROM agents a JOIN hosts h ON h.active_agent_id=a.id
            WHERE a.public_id=:aid AND h.public_id=:host AND a.revoked_at IS NULL"""),
            dict(aid=session["state"]["agent_id"],host=session["host"]))==1)
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        password=getpass.getpass("设置 ops-local 登录密码（14～128 位）:")
        if not 14<=len(password)<=128 or password!=getpass.getpass("再次输入密码:"):
            raise SystemExit("密码长度不合规或两次输入不一致。")
    digest=security.PASSWORDS.hash(password)
    del password
    db=database.connect_engine(migration=True)
    try:
        with db.begin() as conn:
            database.verify_instance(conn)
            if conn.scalar(text("SELECT id FROM users WHERE login=:name"),dict(name=LOGIN)):
                raise SystemExit("账号已存在，未覆盖。请使用原密码。")
            uid=conn.execute(text("INSERT INTO users(login,password_hash,role) VALUES (:name,:digest,'admin')"),
                             dict(name=LOGIN,digest=digest)).lastrowid
            conn.execute(text("""INSERT INTO audit_events(request_id,actor_type,actor_id,action,result,occurred_at)
                VALUES (:rid,'user',:uid,'portal.bootstrap','ok',UTC_TIMESTAMP(6))"""),
                dict(rid=security.new_id(),uid=uid))
    finally:
        db.dispose()
    # 先提交身份再开放读取。写配置失败时保留账号，拒绝未授权的读取。
    for file,cfg,rows in sources:
        for row in rows:
            if uid not in row["readers"]:
                row["readers"].append(uid)
        tmp=file.with_suffix(".new")
        with tmp.open("x") as out:
            json.dump(cfg,out)
        tmp.replace(file)
    print("ops-local 已创建。密码仅保留哈希。")


def portal_model(engine, limit, speech):
    """沿用持久库累计预占。已知有三笔，拒绝用空库重新起算。"""
    from types import SimpleNamespace
    from app import command_model

    with engine.connect() as db:
        database.verify_instance(db)
        require(db.scalar(text("SELECT id FROM users WHERE login=:name AND disabled_at IS NULL AND role='admin'"),dict(name=LOGIN)))
        used=db.scalar(text("SELECT COUNT(*) FROM audit_events WHERE action=:action"),dict(action=command_model.ACTION))
    if not 3 <= used < limit <= 7 or limit * command_model.RESERVE > 881664:
        raise SystemExit(f"累计已预占 {used} 次。历史或上限不符合授权范围，未启用千问。")
    print(f"千问仅限 {LOGIN}，累计已占 {used}/{limit}，新增最多预占 {(limit-used)*command_model.RESERVE/1e7:.7f} 元。")
    print("逐次核对后发送问题、固定提示和工具定义。", "允许单独确认听写文本。" if speech else "禁止发送自由听写。")
    model=command_model.configure(SimpleNamespace(qwen_user=LOGIN,qwen_calls=limit,qwen_fen=9,qwen_diagnosis=False))
    model.allow_transcript=speech
    return model


def serve(engine, limit=None, speech=False):
    from smartops_agent import runtime_reader, log_reader
    runtime_reader.fixed_ps.collect=partial(linux,distro="Ubantu2")
    os.environ["SMARTOPS_LOCAL_SPEECH"]="1"
    security.COOKIE=identity.COOKIE="__Host-smartops-portal"
    security.ORIGINS=identity.ORIGINS={URL}
    tls=database.PRIVATE/"tls"
    cfg=json.loads((HOME/"session.json").read_text())
    state=cfg["state"]
    with engine.connect() as db:
        database.verify_instance(db)
        pk=db.execute(text("SELECT id FROM probes WHERE public_id=:pid"),dict(pid=cfg["pid"])).scalar_one()
        seq=db.execute(text("""SELECT a.last_heartbeat_seq FROM agents a JOIN hosts h ON h.active_agent_id=a.id
            WHERE a.public_id=:aid AND h.public_id=:host AND a.revoked_at IS NULL"""),
            dict(aid=state["agent_id"],host=cfg["host"])).scalar_one()
        uid=db.scalar(text("SELECT id FROM users WHERE login=:login AND role='admin' AND disabled_at IS NULL"),dict(login=LOGIN))
    # 显式终端配置与网页配置互斥，避免网页覆盖部署者设置的上限。
    app.state.model_center=None
    app.state.command_model=None
    if limit is not None:
        app.state.command_model=portal_model(engine,limit,speech)
    elif uid:
        from app.model_center import Center
        center=Center(HOME,LOGIN,uid)
        app.state.model_center=center
        if center.options and center.options.enabled:
            app.state.command_model=center.model
    app.mount("/",StaticFiles(directory=HOME/"www",html=True))
    api=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=18443,
        ssl_keyfile=str(tls/"server.key"),ssl_certfile=str(tls/"server.pem"),
        proxy_headers=False,access_log=False,log_level="warning",limit_concurrency=24))
    # 独立服务线程运行 HTTPS。主线程只传递受限 Agent 凭证，不模拟网站用户。
    def web():
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as loop:
            loop.run(api.serve())
    auth={"Authorization":"Bearer "+state["token"]}
    run_id=security.new_id()
    with server(ThreadingHTTPServer,Entry,port=cfg["port"]) as site, ThreadPoolExecutor(2) as pool:
        site.path=HOME/"access.log"
        site.code=200
        task=pool.submit(web)
        try:
            for _ in range(120):
                if api.started or task.done():
                    break
                time.sleep(.1)
            require(api.started)
            with httpx.Client(base_url=URL+"/api/v1/",trust_env=False,
                    verify=ssl.create_default_context(cafile=str(tls/"ca.pem"))) as agent, monitor_site(pk) as monitor:
                next_at=0
                points=pool.submit(sample)
                stop=HOME/"stop.request"
                previous=stop.stat().st_mtime_ns if stop.exists() else None
                while not task.done():
                    if stop.exists() and stop.stat().st_mtime_ns!=previous:
                        break
                    if monitor.done():
                        monitor.result()
                        raise RuntimeError("scheduler")
                    if time.monotonic()>=next_at:
                        seq+=1
                        agent.post("agent/heartbeats",headers=auth,json=dict(seq=seq,run_id=run_id,
                                sent_at=security.stamp(security.utc()))).raise_for_status()
                        if not next_at:
                            print(URL+"/#/  ·  Ubantu2 心跳已确认  ·  Ctrl+C 停止",flush=True)
                        next_at=time.monotonic()+5
                    if points.done():
                        for point in points.result():
                            agent.post("agent/snapshots",headers=auth,json=point).raise_for_status()
                        points=pool.submit(sample)
                    for kind in runtime_reads.COMMANDS:
                        runtime_reader.poll(agent,state,kind,[kind])
                    log_reader.poll(agent,state,"entry",site.path)
                    time.sleep(.8)
        finally:
            api.should_exit=True


if __name__=="__main__":
    try:
        args=sys.argv[1:]
        online=len(args)==3 and args[0]=="qwen" and args[1] in ("4","5","6","7") and args[2] in ("text","speech")
        require(online or args in (["init"],["start"]))
        with instance(False) as engine:
            if sys.argv[1]=="init":
                initialize()
            else:
                serve(engine,int(args[1]) if online else None,online and args[2]=="speech")
    except KeyboardInterrupt:
        print("控制台已停止，持久库已保留。")
    except Exception as exc:
        import traceback
        print("启动或运行中断",type(exc).__name__,[f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__])
        sys.exit(1)
