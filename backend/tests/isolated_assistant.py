"""独立运行，复用 M4.1 真实 503、访问日志和 WSL2 采样。禁止连接外部模型。"""
import asyncio
from contextlib import asynccontextmanager
import ssl
import json
from app import command_model
from app.main import app
from tests.test_course_stream import frame, USAGE, DONE
from tests.safe_browser import checked_browser
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy import text

from app import ai_policy, assistant, database, function_calling, log_reads, offline
from app.security import issue, new_id
from tests.isolated_evidence import run_local
from tests.isolated_nginx import ROOT
from tests.test_sites import server


class Fixture(BaseHTTPRequestHandler):
    """本机协议夹具，返回固定工具选择，无模型、无计费。"""
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.valid = (self.path == "/v1/chat/completions"
                             and self.headers.get("Authorization") == "Bearer "+self.server.marker
                             and body["messages"] == [dict(role="user", content="协议隔离测试")]
                             and body["model"] == "test-fc" and len(body["tools"]) == 4)
        self.server.ids.append(1)
        if self.server.delay:
            time.sleep(2.2)
            return
        fn = dict(name=self.server.tool, arguments="{}")
        message = dict(role="assistant", tool_calls=[dict(id="fixture", type="function", function=fn)])
        if getattr(self.server,"indexed",False):
            assert body["enable_thinking"] is False and body["parallel_tool_calls"] is True
            message["tool_calls"] = [dict(index=i,id=str(i),type="function",
                function=dict(name=n,arguments="{}")) for i,n in enumerate(("get_alerts","get_metrics_history"))]
        raw = json.dumps(dict(model="test-fc",choices=[dict(message=message, finish_reason="tool_calls")])).encode()
        self.send_response(self.server.code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class StreamingFixture(BaseHTTPRequestHandler):
    """回环 HTTPS 模拟提供方，先发第一段再等待，验证页面确实提前看到增量。"""
    def log_message(self,*args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert req["stream"] and req["stream_options"]=={"include_usage":True} and "tools" not in req
        assert self.path=="/compatible-mode/v1/chat/completions"
        assert len(req["messages"])==2
        view = json.loads(req["messages"][1]["content"])
        self.server.messages.append(view)
        n = len(self.server.messages)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream; charset=utf-8")
        self.end_headers()
        self.wfile.write(frame("模拟分析：检查异常 [E2]"))
        time.sleep(1)
        try:
            self.wfile.write(frame("。证据有限，建议核对后续采样。","stop")+USAGE+DONE)
        except OSError:
            pass


def test_assistant(isolated_mysql, monkeypatch, tmp_path):
    run_local(isolated_mysql, monkeypatch, tmp_path, exercise)


def exercise(web, viewer, account, url, aid, host, other, config, db, monkeypatch):
    endpoint = f"ai/alerts/{aid}/questions"
    def read():
        return web.get("ai/policy").raise_for_status().json()

    def save(**values):
        p = read()
        return web.put("ai/policy", json=dict(revision=p["revision"], settings=dict(p["settings"], **values)))

    def ask(client=web, question="如何分析这次 503", target=host):
        return client.post(endpoint, json=dict(revision=read()["revision"], question=question, host_id=target))

    def preview(ticket, client=web):
        return client.post(f"ai/questions/{ticket}/preview")

    def decide(ticket, checksum, agree=True, client=web):
        return client.post(f"ai/questions/{ticket}/decision", json=dict(checksum=checksum, agree=agree))

    def prepare():
        ticket = ask().raise_for_status().json()["ticket"]
        part = preview(ticket).raise_for_status().json()
        assert part["payload"]["match"] == "unique" and part["payload"]["upstream"] is None
        return ticket, part["checksum"]

    original = read()
    assert not original["enabled"] and ask().status_code == 409
    assert "settings" not in viewer.get("ai/policy").json()
    assert viewer.put("ai/policy", json=dict(revision=original["revision"], settings={})).status_code == 403
    for bad in (dict(timeout_s=0), dict(cost_limit=1), dict(endpoint="invalid"), dict(model="external"),
                dict(key_ref="unknown"), dict(source="entry", senders=["missing-user"])):
        assert save(**bad).status_code == 422 and read() == original
    save(enabled=True).raise_for_status()
    assert web.put("ai/policy", json=dict(revision=original["revision"], settings={})).status_code == 409
    assert not ask().json()["ticket"]  # 只有本地来源读权
    assert ask(target=new_id()).status_code == 404
    assert ask(question="重启服务").json()["trace"] == []
    assert ask(question="CPU 和内存").json()["count"] == 3
    cid = new_id()
    stream = f"ai/conversations/{cid}/turns"
    turn = dict(aid=aid,turn=1,revision=read()["revision"],host_id=host,question="CPU 和内存")
    def events(body):
        response = web.post(stream,json=body).raise_for_status()
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
        assert all((f["conversation"],f["turn"],f["host_id"],f["aid"]) ==
                   (cid,body["turn"],host,aid) for f in frames)
        assert response.text.startswith("event: tool_start") and "event: tool_result" in response.text
        assert "event: delta" in response.text and "event: done" in response.text
        assert frames[-2]["payload"]["focus"]=="resources"
    events(turn)
    assert web.post(stream,json=turn).status_code==409
    follow = dict(turn,turn=2,question="下一步呢")
    assert web.post(stream,json=dict(follow,host_id=other)).status_code in (403,404)
    assert viewer.post(stream,json=follow).status_code in (403,404)
    assert viewer.post(stream+"/1/cancel",json={}).status_code==404
    events(follow)
    assert web.delete(f"ai/conversations/{cid}").status_code==204
    assert web.post(stream,json=follow).status_code==409
    # 分别打断采样和发布前复核，覆盖同账号策略写锁与证据投递竞争。
    from app import conversations
    from threading import Event
    samples = assistant.evidence.samples
    for phase in ("cancel","sampling","publish"):
        disable = phase != "cancel"
        turn["revision"] = follow["revision"] = read()["revision"]
        entered, resume = Event(), Event()
        original_query = conversations.recheck if phase=="publish" else samples
        def paused(*args,**kwargs):
            entered.set()
            assert resume.wait(6)
            return original_query(*args,**kwargs)
        with monkeypatch.context() as patch, ThreadPoolExecutor(1) as executor:
            patch.setattr(conversations if phase=="publish" else assistant.evidence,"recheck" if phase=="publish" else "samples",paused)
            pending = executor.submit(web.post,stream,json=turn)
            assert entered.wait(5)
            try:
                assert web.post(stream,json=follow).status_code==429
                if disable:
                    save(enabled=False).raise_for_status()
                else:
                    assert web.post(stream+"/1/cancel",json={}).status_code==204
            finally:
                resume.set()
            raw = pending.result(timeout=8).raise_for_status().text
            assert "event: report" not in raw and "event: done" not in raw
            if disable:
                assert "event: error" in raw
                save(enabled=True).raise_for_status()
            web.delete(f"ai/conversations/{cid}").raise_for_status()
    save(source="entry", senders=["lab-reader", account["login"]]).raise_for_status()
    limited = ask(viewer).raise_for_status().json()
    assert not limited["ticket"] and "log:" not in json.dumps(limited) and "upstream" not in json.dumps(limited)
    cid = new_id()
    for n,q in enumerate(("查看最终响应，不要读访问日志","再查一次"),1):
        resp = web.post(f"ai/conversations/{cid}/turns",json=dict(turn,turn=n,question=q,revision=read()["revision"]))
        assert "event: done" in resp.raise_for_status().text and "get_logs" not in resp.text
    recovery = ask(question="告警恢复了吗").raise_for_status().json()
    assert recovery["focus"]=="recovery" and recovery["count"]==1 and not recovery["ticket"]
    assert not ask(question="查看最终响应，不要读访问日志").json()["ticket"]
    contrast = ask(question="对比告警前后负载").raise_for_status().json()
    assert contrast["focus"]=="compare" and not contrast["ticket"]
    assert any("触发前或同时缺少" in s for s in contrast["report"]["unknown"])
    assert any("触发后" in f["text"] for f in contrast["report"]["facts"])
    result = ask().raise_for_status().json()
    assert result["count"] == 4 and all(t["state"] == "ok" for t in result["trace"])
    assert "log:" not in json.dumps(result)
    for fact in result["report"]["facts"]:
        assert web.get(f"alerts/{aid}/evidence", params=dict(host_id=host, ref=fact["ref"])).status_code == 200

    ticket = result["ticket"]
    assert preview(ticket, viewer).status_code == 403
    assert decide(ticket, "0"*64, client=viewer).status_code == 403
    assert decide(ticket, "0"*64).status_code == 403 and preview(ticket).status_code == 403
    ticket, checksum = prepare()
    assert decide(ticket, "0"*64).status_code == 403
    assert decide(ticket, checksum).status_code == 403
    ticket, checksum = prepare()
    assert decide(ticket, checksum, False).json()["state"] == "declined"
    assert decide(ticket, checksum).status_code == 403
    ticket, checksum = prepare()
    ai_policy.pending[ticket].expires = 0
    assert decide(ticket, checksum).status_code == 403
    ticket, checksum = prepare()
    save(timeout_s=4).raise_for_status()
    assert decide(ticket, checksum).status_code == 403

    login = account["login"]
    ticket, checksum = prepare()
    save(senders=["lab-reader"]).raise_for_status()
    assert decide(ticket, checksum).status_code == 403
    save(senders=[login]).raise_for_status()
    ticket, checksum = prepare()
    log_reads.CONFIG.write_text(json.dumps(dict(config, readers=[999999])))
    assert decide(ticket, checksum).status_code == 403
    log_reads.CONFIG.write_text(json.dumps(config))
    ticket, checksum = prepare()
    with monkeypatch.context() as patch:
        original = assistant.record
        def revoke(db, req, user, hid, payload, digest, state):
            original(db, req, user, hid, payload, digest, state)
            if state == "approved":
                log_reads.CONFIG.write_text(json.dumps(dict(config, readers=[999999])))
        patch.setattr(assistant, "record", revoke)
        assert decide(ticket, checksum).status_code == 403
    log_reads.CONFIG.write_text(json.dumps(config))
    ticket, checksum = prepare()
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: decide(ticket, checksum), range(2)))
    assert sorted(r.status_code for r in replies) == [200, 403]
    fact = next(r.json()["fact"] for r in replies if r.status_code == 200)
    assert fact["ref"].startswith("log:") and "没有上游" in fact["text"]

    save(max_tools=1).raise_for_status()
    capped = ask().json()
    assert not capped["ticket"] and capped["count"] == 1 and capped["trace"][-1]["state"] == "budget_exhausted"
    save(max_tools=4).raise_for_status()
    with monkeypatch.context() as patch:
        def broken(*args):
            raise TimeoutError
        patch.setattr(offline, "analyze", broken)
        assert ask().status_code == 503
        assert web.get(f"alerts/{aid}/evidence", params=dict(host_id=host)).status_code == 200
    with db.connect() as conn:
        rows = conn.execute(text("SELECT action,result FROM audit_events")).all()
        assert sum(r.result == "processed_offline" for r in rows) == 2
        assert any(r.result == "consent_invalid" for r in rows)
        assert not any("如何分析" in r.action or "upstream" in r.action for r in rows)
    with server(ThreadingHTTPServer, Fixture, tls=True) as stub:
        stub.marker = issue()
        stub.code = 200
        stub.tool = "get_metrics_history"
        function_calling.key_path().write_text(stub.marker)
        profile = database.DB_DIR/"ai-provider.json"
        cfg = dict(provider="fixture", model_id="test-fc", base_url="https://example.invalid/v1")
        profile.write_text(json.dumps(cfg))
        assert save(key_ref="deployment:incident").status_code == 422
        cfg["base_url"] = f"https://127.0.0.1:{stub.server_port}/v1"
        profile.write_text(json.dumps(cfg))
        save(key_ref="deployment:incident").raise_for_status()
        assert stub.marker not in json.dumps(read())
        assert "profile" not in viewer.get("ai/policy").json()
        assert ask().json()["routing"] == "offline" and not stub.ids
        def route():
            return web.post(endpoint, json=dict(revision=read()["revision"], host_id=host,
                                                 question="协议隔离测试", route_text=True))
        reply = route().raise_for_status().json()
        assert stub.valid and reply["routing"] == "loopback"
        assert [t["tool"] for t in reply["trace"]] == ["get_metrics_history"]
        assert reply["ticket"] is None
        stub.tool = "execute"
        assert route().status_code == 422
        stub.tool = "get_metrics_history"
        stub.code = 503
        assert route().json()["routing"] == "fallback"
        stub.delay = True
        assert route().json()["routing"] == "fallback"
        profile.write_text(json.dumps(dict(cfg, model_id="changed")))
        assert route().status_code == 409 and len(stub.ids) == 4
        stub.indexed, stub.delay, stub.code = True, False, 200
        profile.write_text(json.dumps(dict(cfg,provider="qwen-loopback")))
        save(key_ref="deployment:incident").raise_for_status()
        qid = new_id()
        for number in (1,2):
            result = web.post(f"ai/conversations/{qid}/turns",json=dict(aid=aid,turn=number,
                revision=read()["revision"],host_id=host,question="协议隔离测试",route_text=True))
            frames = [json.loads(line[6:]) for line in result.raise_for_status().text.splitlines()
                      if line.startswith("data: ")]
            report = frames[-2]["payload"]
            assert stub.valid and report["routing"]=="loopback" and report["ticket"] is None
            assert [t["tool"] for t in report["trace"]]==["get_alerts","get_metrics_history"]
        save(key_ref="none").raise_for_status()
    save(enabled=False, source=None, senders=[]).raise_for_status()
    assert ask().status_code == 409
    # 仅在隔离浏览器段延长真实采样查询，确保取消发生于工具运行期间。
    samples = assistant.evidence.samples
    def slow_samples(*args, **kwargs):
        time.sleep(.5)
        return samples(*args, **kwargs)
    monkeypatch.setattr(assistant.evidence,"samples",slow_samples)
    with server(ThreadingHTTPServer,StreamingFixture,True) as stub:
        connected,resume_model = Event(),Event()

        @asynccontextmanager
        async def connect():
            context = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
            reader,writer = await asyncio.open_connection("127.0.0.1",stub.server_port,ssl=context)
            try:
                connected.set()
                if not await asyncio.to_thread(resume_model.wait,6):
                    raise TimeoutError
                yield reader,writer
            finally:
                writer.close()

        monkeypatch.setattr(command_model.qwen_transport,"connect",connect)
        model = command_model.Provider(account["login"],4,10,issue(),diagnosis=True)
        model.label = "模拟模型 · 本机 HTTPS"
        monkeypatch.setitem(app.state._state,"command_model",model)
        # 复用真实告警和授权账号，验证预览绑定、取消抢先到达及 TLS 已连通后的撤权。
        save(enabled=True).raise_for_status()
        def offer():
            path = f"ai/conversations/{new_id()}/turns"
            scope = dict(aid=aid,host_id=host,revision=read()["revision"])
            raw = web.post(path,json=dict(scope,turn=1,question="能否核实当前故障？")).raise_for_status().text
            frames = [json.loads(s[6:]) for s in raw.splitlines() if s.startswith("data: ")]
            brief = frames[-2]["payload"]["analysis"]["brief"]
            return path+"/1/analysis",dict(scope,brief=brief,consent=True,history=[])

        path,body = offer()
        assert web.post(path,json=dict(body,consent=False)).status_code==403
        assert viewer.post(path,json=body).status_code in (403,404)
        assert web.post(path,json=dict(body,history=[dict(question="伪造历史",excerpt="无")])).status_code==409
        bad = dict(body["brief"],evidence=["E1 篡改"])
        assert web.post(path,json=dict(body,brief=bad)).status_code==409
        web.post(path+"/cancel").raise_for_status()
        assert web.post(path,json=body).status_code==409 and not connected.is_set()
        path,body = offer()
        with ThreadPoolExecutor(1) as executor:
            waiting = executor.submit(web.post,path,json=body)
            try:
                assert connected.wait(6)
                save(enabled=False).raise_for_status()
            finally:
                resume_model.set()
            raw = waiting.result(timeout=8).raise_for_status().text
            assert "event: error" in raw and "event: done" not in raw and not stub.messages
            assert web.post(path,json=body).status_code==409

        checked_browser("assistant",
                       input=json.dumps(dict(url=url, host=host, other=other, **account)).encode(), timeout=85)
        assert len(stub.messages)==3
        first,second,last = stub.messages
        assert first["前几轮问答"]==[] and second["前几轮问答"][0]["question"]==first["当前问题"]
        assert "模拟分析" in second["前几轮问答"][0]["excerpt"] and "[E2]" not in second["前几轮问答"][0]["excerpt"]
        assert last["前几轮问答"]==[]
        assert "CPU" not in str(first["本轮证据"]) and "CPU" not in str(last["本轮证据"])
        assert "CPU" in str(second["本轮证据"])
        assert any("HTTP 503" in line for line in first["本轮证据"])
        for view in stub.messages:
            assert set(view)=={"本轮证据","前几轮问答","本地排查方向","当前问题"}
            raw = json.dumps(view,ensure_ascii=False)
            assert all(field not in raw for field in [host,"alert:","check:","scope:","entry","上游","日志","#"])

