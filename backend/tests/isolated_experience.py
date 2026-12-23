"""一次性课程体验。仅接受专用临时库，Edge 关闭后退出，不打印账号或会话。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import re
import ssl
import subprocess
import time

import httpx
import pytest
from sqlalchemy import text

from app import database, egress, identity, log_reads, runtime_reads, security, site_worker
from app.main import app
from app.security import new_id, stamp, utc
from tests.isolated_evidence import Entry, sample
from tests.isolated_nginx import ROOT, api_server
from tests.test_fixed_ps import linux
from tests.test_sites import server


@contextmanager
def monitor_site(pk):
    """本机探测独立于心跳、WSL 和浏览器，仍走原始计划、截止时间与缺测判定。"""
    stop = Event()
    def monitor():
        while not stop.wait(.25):
            if pk in site_worker.due():
                asyncio.run(site_worker.check(pk))
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(monitor)
        try:
            yield task
        finally:
            stop.set()
            task.result()


def test_experience(request, isolated_mysql, tmp_path, monkeypatch):
    mode = request.config.getoption("--experience")
    if not mode:
        pytest.skip("dedicated launcher only")
    if (not isolated_mysql or database.DB_PORT == 13306 or database.DB_DIR == database.PRIVATE/"db"
            or getattr(app.state,"ps_selector",None) is not None):
        raise RuntimeError("isolation")
    course = None
    if mode=="course":
        from app.course_run import preflight
        try:
            preflight()
        except Exception:
            print("原账本不可访问或授权前缀不匹配，未请求密钥，禁止重建。",flush=True)
            raise
    monkeypatch.syspath_prepend(str(ROOT/"agent"))
    from smartops_agent import runtime_reader, log_reader
    monkeypatch.setattr(runtime_reader.fixed_ps,"collect",partial(linux,distro="Ubantu2"))
    monkeypatch.setenv("SMARTOPS_LOCAL_SPEECH","1")
    cookie = "__Host-smartops-"+new_id()
    for module in (security,identity):
        monkeypatch.setattr(module,"COOKIE",cookie)
    with server(ThreadingHTTPServer,Entry) as entry, api_server(monkeypatch) as (url,account):
        for module in (security,identity):
            monkeypatch.setattr(module,"ORIGINS",{url})
        entry.path = tmp_path/"access.log"
        target = dict(host="127.0.0.1",ips=["127.0.0.1"],port=entry.server_port,location="loopback",scheme="http")
        egress.CONFIG.write_text(json.dumps(dict(targets=dict(lab=target))))
        opts = dict(base_url=url+"/api/v1/",trust_env=False,
                    verify=ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem")))
        with httpx.Client(**opts,headers={"Origin":url}) as web, httpx.Client(**opts) as agent:
            print("初始化当前实例账号与非特权 WSL Agent",flush=True)
            web.headers["X-CSRF-Token"]=web.post("session",json=account).raise_for_status().json()["csrf"]
            def post(path, **body):
                return web.post(path,json=body).raise_for_status().json()
            host = post("hosts",name="课程体验 Linux",scope="wsl2",interval_s=5)["id"]
            token = post(f"hosts/{host}/enrollments")["enrollment"]
            state = agent.post("agents/register",headers={"Authorization":"Enrollment "+token},
                json=dict(hostname="lab",os="Linux",version="0.1.0")).raise_for_status().json()
            auth = {"Authorization":"Bearer "+state["token"]}
            with isolated_mysql.connect() as db:
                uid = db.scalar(text("SELECT id FROM users WHERE login='drill-admin'"))
            source = dict(host_id=host,agent_id=state["agent_id"],readers=[uid])
            runtime_reads.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
                dict(source,operation=k) for k in runtime_reads.COMMANDS if k!=runtime_reads.PS])))
            print("采集同一 Linux 环境的告警前指标",flush=True)
            def upload(rows):
                for point in rows:
                    agent.post("agent/snapshots",headers=auth,json=point).raise_for_status()
            if mode in ("course","rehearse"):
                from tests.course_session import Session, trial
                course = Session(uid,host,trial.read_key() if mode=="course" else None)
                monkeypatch.setattr(app.state,"course",course,raising=False)
                print(course.label,"请等待自动验证，勿刷新页面。",flush=True)
            upload(sample())
            pid = post("probes",name="本机入口故障",endpoint="lab",hosts=[host],
                rule=dict(interval_s=10,timeout_s=1,failures=1,successes=1,retries=0))["id"]
            log_reads.CONFIG.write_text(json.dumps(dict(source,source="entry",probe_id=pid)))
            policy = web.get("ai/policy").raise_for_status().json()
            web.put("ai/policy",json=dict(revision=policy["revision"],settings=dict(policy["settings"],
                enabled=True,source="entry",senders=[account["login"]]))).raise_for_status()
            pk, = site_worker.due()
            asyncio.run(site_worker.check(pk))
            with monitor_site(pk) as scheduler:
                aid = web.get("alerts").raise_for_status().json()["items"][0]["id"]
                path = f"alerts/{aid}/evidence"
                evidence = web.get(path,params=dict(host_id=host)).raise_for_status().json()
                check = evidence["checks"][0]
                assert check["attempts"][-1]["status"]==503
                post(f"hosts/{host}/read-requests",source="entry",check_id=check["id"])
                assert log_reader.poll(agent,state,"entry",entry.path)
                linked = web.get(path,params=dict(host_id=host)).raise_for_status().json()
                assert linked["checks"][0]["log"]["outcome"]=="unique"
                print("已建立回环 503、入口日志与隔离 HTTPS，启动独立 Edge",flush=True)
                smoke = mode=="smoke"
                seq = serve_window(account,url,host,aid,smoke,course,entry,agent,state,auth,scheduler,
                                   web,pid,post,upload)
                if smoke:
                    assert seq>=3 and web.get(path,params=dict(host_id=host)).raise_for_status().json()["recovered"]
                    with isolated_mysql.connect() as db:
                        checks, gaps = db.execute(text("""SELECT COUNT(*),SUM(reason='missing')
                            FROM site_checks WHERE probe_id=:pk"""),dict(pk=pk)).one()
                        assert checks>=3 and not gaps
                        print("Real probe checks",checks,"missing",gaps or 0,flush=True)
                    print("Edge、实时 Linux 命令、五轮 SSE、日志拒绝与 503 → 200 恢复通过",flush=True)


def serve_window(account,url,host,aid,smoke,course,entry,agent,state,auth,scheduler,
                 web,pid,post,upload,*,product=False,last_seq=0,console=False):
    from smartops_agent import runtime_reader, log_reader
    # 窗口与采样同生命周期。主循环异常时也必须结束本次创建的子进程。
    with ThreadPoolExecutor(2) as pool, subprocess.Popen(
            ["node","e2e/experience.cjs"],cwd=ROOT/"frontend",stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,stdout=subprocess.PIPE if course else subprocess.DEVNULL) as browser:
        payload = json.dumps(dict(account,url=url,host=host,aid=aid,smoke=smoke,product=product)).encode()
        if course:
            payload = json.dumps(dict(account,url=url,host=host,aid=aid,smoke=not course.live,
                                      course=course.label)).encode()
            window = pool.submit(course.interact,browser,payload)
        else:
            window = pool.submit(browser.communicate,input=payload,timeout=85 if smoke else 8*3600)
        try:
            future = pool.submit(sample)
            run_id, seq, last = new_id(), last_seq, 0
            opened, linked_id = time.monotonic(), aid
            print("关闭体验标签页结束。窗口保持开启期间持续采样。",flush=True)
            if not smoke and not course and not console:
                import msvcrt
                print("按 R 将测试网站恢复为 200，按 F 返回 503。请等下轮检查。",flush=True)
            while not window.done():
                if course and time.monotonic()-opened>1800:
                    raise TimeoutError
                if not smoke and not course and not console and msvcrt.kbhit():
                    key = msvcrt.getwch().lower()
                    if key in ("r","f"):
                        entry.code = 200 if key=="r" else 503
                        print("本机测试目标",entry.code,flush=True)
                if smoke and time.monotonic()-opened>=20:
                    entry.code=200
                if time.monotonic()-last>=5:
                    seq+=1
                    last=time.monotonic()
                    agent.post("agent/heartbeats",headers=auth,json=dict(seq=seq,run_id=run_id,
                        sent_at=stamp(utc()))).raise_for_status()
                    if scheduler.done():
                        scheduler.result()
                    # 恢复期间也维持脚本会话，并限定当前测试探针。
                    alerts = web.get("alerts",params={"pid":pid}).raise_for_status().json()["items"]
                    if entry.code==503:
                        if alerts and alerts[0]["id"]!=linked_id:
                            linked_id = alerts[0]["id"]
                            event = web.get(f"alerts/{linked_id}/evidence",
                                params=dict(host_id=host)).raise_for_status().json()
                            first = next(c for c in event["checks"] if c["scheduled_at"]==event["fired"])
                            post(f"hosts/{host}/read-requests",source="entry",check_id=first["id"])
                            log_reader.poll(agent,state,"entry",entry.path)
                if future.done():
                    upload(future.result())
                    future = pool.submit(sample)
                for kind in runtime_reads.COMMANDS:
                    runtime_reader.poll(agent,state,kind,[kind])
                time.sleep(1)
            try:
                _, errors = window.result()
            except Exception:
                print("验收未完成。保留预占与历史，停止后请勿重跑付费入口。",flush=True)
                raise
            if browser.returncode:
                match = re.search(rb"Web check failed experience[.]cjs:(\d{1,5})",errors)
                print("Edge stopped at",int(match[1]) if match else "unknown",flush=True)
                raise RuntimeError("Edge experience failed")
        finally:
            if browser.poll() is None:
                browser.terminate()
    return seq
