"""已授权的正式产品联合验收。只约束本进程，既不读旧实验库，也不替用户同意。"""
import asyncio
import json
import os
import ssl
import sys
import time
import traceback
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if __name__=="__main__":
    sys.path[:0] = [str(ROOT/p) for p in ("backend","agent",".")]

import httpx
import pytest
from sqlalchemy import text

from app import command_model, database, egress, identity, log_reads, runtime_reads, security
from app.admin import provision
from app.model_analysis import RequestData
from app.main import app
from app.qwen_contract import MODEL, RESERVE
from deploy.accept_db import HOME, instance, require
from tests.isolated_evidence import Entry, sample
from tests.isolated_experience import monitor_site, serve_window
from tests.isolated_nginx import api_server
from tests.test_fixed_ps import linux
from tests.test_sites import server

QUESTIONS = ("这台机器开机多久了？","硬盘快满了没有","帮忙查查剩余内存","有哪些服务端口在监听")
FIRST = "这次告警有哪些可核实的原因？"
NEXT = "刚才的判断还缺什么证据？"


class Scope:
    """以已提交审计数定位下一项。后端已核对会话、当轮证据和上轮摘录摘要。"""
    def __init__(self,host,aid):
        self.host,self.aid = host,aid
        self.voice(None)

    def voice(self,sid):
        self.record = (sid,time.monotonic())

    def allows(self,n,sid,host,purpose,data):
        if host!=self.host or not data or not data.consent:
            return False
        if purpose=="command":
            if n<4:
                return data.question==QUESTIONS[n] and not data.voice_intent
            owner,start = self.record
            return (n==4 and owner is not None and owner==sid and time.monotonic()-start<120
                    and data.voice_intent=="commands.ps.v1" and data.message()=="查询正在运行的进程清单")
        if purpose!="analysis" or data.aid!=self.aid or data.brief.topic!="告警排查":
            return False
        if data.brief.evidence!=["E1 网站告警尚未确认恢复","E2 触发检查：HTTP 503，尝试 1 次"]:
            return False
        if n==5:
            return data.brief.question==FIRST and not data.history
        return (n==6 and data.brief.question==NEXT and len(data.history)==1
                and data.history[0].question==FIRST and 0<len(data.history[0].excerpt)<=160)


def used(engine):
    with engine.connect() as db:
        database.verify_instance(db)
        return db.scalar(text("SELECT COUNT(*) FROM audit_events WHERE action=:a"),dict(a=command_model.ACTION))


def wait_alert(web,pid,entry):
    # 停机期间允许调度器按原逻辑标记缺测。上轮未恢复时，先观察一次真实 200。
    def current():
        items = web.get("alerts",params={"pid":pid}).raise_for_status().json()["items"]
        return items[0]["id"] if items and not items[0]["recovered_at"] else None
    for code in (200,503):
        entry.code = code
        for _ in range(80):
            aid = current()
            if bool(aid)==(code==503):
                break
            time.sleep(.25)
        else:
            raise TimeoutError("probe")
    return aid


async def check_tls():
    # 仅在用户显式启动 Live 时握手，失败不读取密钥、不预占。
    async with asyncio.timeout(15):
        async with command_model.qwen_transport.connect():
            pass


def verify_preview(web,host,hid,aid):
    """离线核对实际 SSE 生成的授权材料，不提供任何模型传输能力。"""
    path = "ai/conversations/"+str(security.new_id())
    revision = web.get("ai/policy").raise_for_status().json()["revision"]
    scope = dict(aid=aid,host_id=host,revision=revision)
    app.state.command_model = SimpleNamespace(diagnosis=True,label="本地预览核对",permits=lambda u: u.login=="drill-admin")
    try:
        raw = web.post(path+"/turns",json=dict(scope,turn=1,question=FIRST)).raise_for_status().text
        frames = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: ")]
        brief = frames[-2]["payload"]["analysis"]["brief"]
        data = RequestData(**scope,brief=brief,consent=True,history=[])
        require(Scope(hid,aid).allows(5,None,hid,"analysis",data))
        web.delete(path).raise_for_status()
    finally:
        app.state.command_model = None


def run(engine,live,patch,*,console=False):
    from smartops_agent import runtime_reader, log_reader
    runtime_reader.fixed_ps.collect = partial(linux,distro="Ubantu2")
    os.environ["SMARTOPS_LOCAL_SPEECH"]="1"
    require(MODEL=="qwen3.6-flash-2026-04-16" and RESERVE==125952)
    n = used(engine)
    print(f"正式验收已预占 {n}/7，预占上限 0.0881664 元。",flush=True)
    require(console or (n<7 if live else n==0))
    # 第七问依赖第一轮在内存中的真实回答。进程退出后不伪造、不补发。
    if live and n==6:
        raise SystemExit("诊断会话已结束，不能单独补发追问。")
    path = HOME/"session.json"
    saved = json.loads(path.read_text()) if path.exists() else None
    if saved:
        account = saved["account"]
    else:
        require(not live and not console)
        account = dict(login="drill-admin",password=security.issue())
        provision(**account)
    security.COOKIE = identity.COOKIE = "__Host-smartops-"+security.new_id()
    port = saved["port"] if saved else 0
    with server(ThreadingHTTPServer,Entry,port=port) as entry, api_server(patch,account,console=console) as (url,_):
        security.ORIGINS = identity.ORIGINS = {url}
        entry.path = HOME/"access.log"
        target = dict(host="127.0.0.1",ips=["127.0.0.1"],port=entry.server_port,location="loopback",scheme="http")
        egress.CONFIG.write_text(json.dumps(dict(targets=dict(lab=target))))
        opts = dict(base_url=url+"/api/v1/",trust_env=False,
                    verify=ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem")))
        with httpx.Client(**opts,headers={"Origin":url}) as web, httpx.Client(**opts) as agent:
            web.headers["X-CSRF-Token"]=web.post("session",json=account).raise_for_status().json()["csrf"]

            def post(path,**body):
                return web.post(path,json=body).raise_for_status().json()

            if not saved:
                host = post("hosts",name="课程验收 Linux",scope="wsl2",interval_s=5)["id"]
                token = post(f"hosts/{host}/enrollments")["enrollment"]
                state = agent.post("agents/register",headers={"Authorization":"Enrollment "+token},
                    json=dict(hostname="lab",os="Linux",version="0.1.0")).raise_for_status().json()
                pid = post("probes",name="本机入口故障",endpoint="lab",hosts=[host],
                    rule=dict(interval_s=10,timeout_s=1,failures=1,successes=1,retries=0))["id"]
                with engine.connect() as db:
                    uid = db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
                source = dict(host_id=host,agent_id=state["agent_id"],readers=[uid])
                runtime_reads.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
                    dict(source,operation=k) for k in runtime_reads.COMMANDS if k!=runtime_reads.PS])))
                log_reads.CONFIG.write_text(json.dumps(dict(source,source="entry",probe_id=pid)))
                policy = web.get("ai/policy").raise_for_status().json()
                web.put("ai/policy",json=dict(revision=policy["revision"],settings=dict(policy["settings"],
                    enabled=True,source="entry",senders=[account["login"]]))).raise_for_status()
                with path.open("x") as out:
                    json.dump(dict(account=account,host=host,state=state,pid=pid,port=entry.server_port),out)
            else:
                host,state,pid = saved["host"],saved["state"],saved["pid"]
            auth = {"Authorization":"Bearer "+state["token"]}

            def upload(rows):
                for point in rows:
                    agent.post("agent/snapshots",headers=auth,json=point).raise_for_status()

            with engine.connect() as db:
                pk = db.execute(text("SELECT id FROM probes WHERE public_id=:pid"),dict(pid=pid)).scalar_one()
                hid = db.execute(text("SELECT id FROM hosts WHERE public_id=:host"),dict(host=host)).scalar_one()
                # 心跳序号绑定 Agent 身份，切换运行 ID 也必须单调递增。
                last_seq = db.execute(text("""SELECT last_heartbeat_seq FROM agents
                    WHERE public_id=:agent AND host_id=:host AND revoked_at IS NULL"""),
                    dict(agent=state["agent_id"],host=hid)).scalar_one()
            if console:
                # 常规浏览不注入故障、不请求模型，不重放任何验收步骤。
                require(not live and not getattr(app.state,"command_model",None))
                entry.code = 200
                print(f"本机控制台 {url}/#/assistant · 即将在独立 Edge 窗口自动登录。",flush=True)
                upload(sample())
                with monitor_site(pk) as scheduler:
                    serve_window(account,url,host,None,False,None,entry,agent,state,auth,scheduler,
                                 web,pid,post,upload,last_seq=last_seq,console=True)
                return
            print("采集 Linux 指标并等待本机 HTTP 503 告警…",flush=True)
            upload(sample())
            with monitor_site(pk) as scheduler:
                aid = wait_alert(web,pid,entry)
                route = f"alerts/{aid}/evidence"
                def evidence():
                    return web.get(route,params=dict(host_id=host)).raise_for_status().json()
                check = evidence()["checks"][0]
                require(check["attempts"][-1]["status"]==503)
                post(f"hosts/{host}/read-requests",source="entry",check_id=check["id"])
                require(log_reader.poll(agent,state,"entry",entry.path))
                require(evidence()["checks"][0]["log"]["outcome"]=="unique")
                print(f"已核实隔离告警 #{aid} 和入口日志。",flush=True)
                if not live:
                    verify_preview(web,host,hid,aid)
                    print("实际诊断预览与授权字段一致。",flush=True)
                else:
                    asyncio.run(check_tls())
                    model = command_model.configure(SimpleNamespace(qwen_user=account["login"],qwen_calls=7,
                                                                    qwen_fen=9,qwen_diagnosis=True))
                    require(model.limit==7)
                    model.scope = Scope(hid,aid)
                    app.state.command_model = model
                    print("按顺序逐次核对并确认。关闭页面退出，不自动重试。",flush=True)
                    for i,q in enumerate((*QUESTIONS,"语音：列出所有进程",FIRST,NEXT),1):
                        if i>n:
                            print(i,q,flush=True)
                try:
                    serve_window(account,url,host,aid,not live,None,entry,agent,state,auth,scheduler,
                                 web,pid,post,upload,product=live,last_seq=last_seq)
                    if not live:
                        require(evidence()["recovered"] and used(engine)==0)
                        print("Edge 真实 WSL 命令、本地五轮与 503 → 200 恢复核验通过。",flush=True)
                finally:
                    app.state.command_model = None
                    print(f"本实例累计预占 {used(engine)}/7。",flush=True)


if __name__=="__main__":
    try:
        require(sys.argv[1:] in (["smoke"],["live"],["console"]))
        live = sys.argv[1]=="live"
        with instance(sys.argv[1]=="smoke") as engine, pytest.MonkeyPatch.context() as patch:
            run(engine,live,patch,console=sys.argv[1]=="console")
    except SystemExit:
        raise
    except BaseException as exc:
        # 不转储请求、数据库参数、凭证或模型响应。
        if isinstance(exc,httpx.HTTPStatusError):
            print("本地 API 状态",exc.response.status_code)
        frames = traceback.extract_tb(exc.__traceback__)
        print("安全停止",type(exc).__name__,[(Path(f.filename).name,f.lineno) for f in frames[-7:]])
        sys.exit(1)
