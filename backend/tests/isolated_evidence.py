"""单独运行。一次性 MySQL、回环故障入口、真实 WSL2 采样、日志读取器和 Edge。"""
import asyncio
import json
import ssl
import subprocess
from tests.safe_browser import checked_browser
import time
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

import httpx
from sqlalchemy import text

from app import database, egress, evidence, log_reads, site_worker
from app.admin import provision
from app.security import issue, new_id, stamp, utc
from tests.isolated_nginx import ROOT, api_server
from tests.test_monitor import fixture_sample
from tests.test_sites import Website, server


class Entry(Website):
    def do_GET(self):
        # 入口直接返回 503，没有上游。不能从响应码推断上游状态。
        with self.server.path.open("a", encoding="ascii") as out:
            out.write(f"{time.time():.3f} entry {self.headers['X-Request-ID']} {self.server.code} -\n")
        super().do_GET()


def sample():
    script = """
import json,time
from smartops_agent.sampler import Sampler
s=Sampler()
first=s.snapshot(5)
time.sleep(5)
print(json.dumps([first,s.snapshot(5)]))
"""
    run = subprocess.run(["wsl.exe", "-d", "Ubantu2", "--exec", "../.local/agent-linux/bin/python",
                          "-B", "-c", script], cwd=ROOT/"agent", capture_output=True, timeout=35)
    if run.returncode:
        raise RuntimeError("WSL sampler failed")
    return json.loads(run.stdout)


def test_local(isolated_mysql, monkeypatch, tmp_path):
    run_local(isolated_mysql, monkeypatch, tmp_path)


def run_local(isolated_mysql, monkeypatch, tmp_path, extension=None):
    assert isolated_mysql is not None and database.DB_PORT != 13306
    monkeypatch.syspath_prepend(str(ROOT))
    from agent.smartops_agent.log_reader import poll
    monkeypatch.setattr(egress, "CONFIG", tmp_path/"sites.json")
    monkeypatch.setattr(log_reads, "CONFIG", tmp_path/"source.json")
    with server(ThreadingHTTPServer, Entry) as entry, api_server(monkeypatch) as (url, account):
        entry.path = tmp_path/"access.log"
        target = dict(host="127.0.0.1", ips=["127.0.0.1"], port=entry.server_port,
                      location="loopback", scheme="http")
        egress.CONFIG.write_text(json.dumps(dict(targets=dict(lab=target))))
        tls = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
        opts = dict(base_url=url+"/api/v1/", verify=tls, trust_env=False)
        with (httpx.Client(**opts, headers={"Origin": url}) as web, httpx.Client(**opts) as agent,
              httpx.Client(**opts, headers={"Origin": url}) as viewer):
            web.headers["X-CSRF-Token"] = web.post("session", json=account).raise_for_status().json()["csrf"]
            host, other, outsider = [web.post("hosts", json=dict(name=name, scope="wsl2", interval_s=5))
                                     .raise_for_status().json()["id"] for name in ("Linux Lab", "Empty", "Outside")]
            ticket = web.post(f"hosts/{host}/enrollments").raise_for_status().json()["enrollment"]
            identity = agent.post("agents/register", headers={"Authorization":"Enrollment "+ticket},
                                  json=dict(hostname="lab", os="Linux", version="0.1.0")).raise_for_status().json()
            pid = web.post("probes", json=dict(name="入口联查", endpoint="lab", hosts=[host, other],
                           rule=dict(interval_s=10, timeout_s=1, failures=1, successes=1, retries=0))
                           ).raise_for_status().json()["id"]
            reader = dict(login="lab-reader", password=issue())
            provision(**reader, role="viewer")
            viewer.headers["X-CSRF-Token"] = viewer.post("session", json=reader).raise_for_status().json()["csrf"]
            with isolated_mysql.connect() as db:
                users = dict(db.execute(text("SELECT login,id FROM users")).all())
            uid = users["lab-reader"]
            config = dict(source="entry", probe_id=pid, agent_id=identity["agent_id"],
                          host_id=host, readers=[users["drill-admin"]])
            log_reads.CONFIG.write_text(json.dumps(config))
            pk, = site_worker.due()
            asyncio.run(site_worker.check(pk))
            aid = web.get("alerts").raise_for_status().json()["items"][0]["id"]
            path = f"alerts/{aid}/evidence"
            query = dict(host_id=host)
            def get(client=web, **params):
                return client.get(path, params=dict(query, **params))

            assert agent.get(path).status_code == 401
            context = web.get(path).raise_for_status().json()
            assert len(context["hosts"]) == 2 and "checks" not in context and "samples" not in context
            assert get(host_id=outsider).status_code == 404
            assert get(start="arbitrary").status_code == 422
            assert web.get(path+"?host_id="+host+"&host_id="+other).status_code == 422
            assert get(ref="check:9999").status_code == 404
            assert get(ref="alert:9999").status_code == 404
            assert get(ref="x"*65).status_code == 422
            before = get().raise_for_status().json()
            check, = before["checks"]
            assert check["attempts"][-1]["status"] == 503 and entry.ids == [check["final_request_id"]]
            assert not before["samples"] and not check["log"]
            def read_log():
                web.post(f"hosts/{host}/read-requests", json=dict(source="entry", check_id=check["id"])
                         ).raise_for_status()
                assert poll(agent, identity, "entry", entry.path)
                return get().raise_for_status().json()["checks"][0]["log"]

            exact = read_log()
            assert exact["outcome"] == "unique" and exact["upstream"] is None
            auth = {"Authorization":"Bearer "+identity["token"]}
            real = sample()
            for point in real:
                agent.post("agent/snapshots", json=point, headers=auth).raise_for_status()
            packet = get().raise_for_status().json()
            assert packet["near"] is None and packet["samples"][0]["cpu_quality"] == "warmup"
            assert [s["batch"] for s in packet["samples"]] == [s["batch_id"] for s in real]
            for point, row in zip(real, packet["samples"]):
                assert point["metrics"]["cpu_pct"] == row["cpu"]
                assert point["metrics"]["mem_pct"] == row["memory"]
            metric = packet["samples"][-1]["ref"]
            assert get(host_id=other, ref=metric).status_code == 404
            assert get(host_id=other, ref=exact["ref"]).status_code == 404
            assert get(viewer).status_code == 404
            probe_grant = f"probes/{pid}/grants/{uid}"
            host_grant = f"users/{uid}/grants/{host}"
            web.put(probe_grant, json=dict(rights=["read"])).raise_for_status()
            assert not viewer.get(path).json()["hosts"] and get(viewer).status_code == 404
            web.put(host_grant, json=dict(enabled=True)).raise_for_status()
            limited = get(viewer, ref=metric).raise_for_status().json()
            assert not limited["source"] and not limited["checks"][0]["log"]
            assert get(viewer, ref=exact["ref"]).status_code == 404
            if extension:
                extension(web, viewer, account, url, aid, host, other, config, isolated_mysql, monkeypatch)
                return
            # 取数后、响应前用独立 HTTPS 会话提交撤权，验证旧快照无法越过最终检查。
            original = evidence.samples
            def withdraw(*args):
                rows = original(*args)
                web.put(host_grant, json=dict(enabled=False)).raise_for_status()
                return rows

            with monkeypatch.context() as patch:
                patch.setattr(evidence, "samples", withdraw)
                assert get(viewer, ref=metric).status_code == 404
            assert get(viewer, ref=metric).status_code == 404
            web.put(host_grant, json=dict(enabled=True)).raise_for_status()
            web.put(probe_grant, json=dict(rights=[])).raise_for_status()
            assert get(viewer, ref=metric).status_code == 404
            checked_browser("evidence",
                           input=json.dumps(dict(url=url, host=host, other=other, **account,
                                                 memory=packet["samples"][-1]["memory"])).encode(), timeout=65)

            # 以下合成边界在截图之后才写入，避免混入实测。
            raw = entry.path.read_text()
            entry.path.write_text(raw.replace(entry.ids[0], "-"))
            candidate = read_log()
            assert candidate["outcome"] == "candidate" and candidate["at"] is None
            assert get(ref=exact["ref"]).status_code == 404
            log_reads.CONFIG.write_text(json.dumps(dict(config, readers=[uid])))
            assert get(ref=candidate["ref"]).status_code == 404
            assert get().json()["checks"][0]["log"] is None
            zero = fixture_sample()
            zero.update(interval_s=5, sampled_at=stamp(utc()-timedelta(seconds=60)), quality={})
            zero["metrics"]["cpu_pct"] = 0
            agent.post("agent/snapshots", json=zero, headers=auth).raise_for_status()
            stale = next(p for p in get().json()["samples"] if p["batch"] == zero["batch_id"])
            assert stale["cpu"] == 0 and stale["stale"] and stale["cpu_quality"] == "valid"
            assert get().json()["near"] is None
            # 合成半开窗两端与触发同刻，分别核对包含、排除以及零值可回查。
            for at in ("start", "fired"):
                zero.update(batch_id=new_id(), sampled_at=context[at])
                agent.post("agent/snapshots", json=zero, headers=auth).raise_for_status()
            fired = datetime.fromisoformat(context["fired"]).replace(tzinfo=None)
            with isolated_mysql.connect() as db:
                hid = db.scalar(text("SELECT id FROM hosts WHERE public_id=:id"), dict(id=host))
                left, _, _ = evidence.samples(db, hid, fired-timedelta(minutes=5), fired, utc(), fired)
                assert left and all(row["at"] < context["fired"] for row in left)
            points = get().json()
            assert points["samples"][0]["at"] == context["start"]
            assert points["near"] == next(r["ref"] for r in points["samples"] if r["at"] == context["fired"])
            assert get(ref=points["near"]).status_code == 200
            assert get(ref="log:"+new_id()).status_code == 404
            web.put(probe_grant, json=dict(rights=["read"])).raise_for_status()
            checked_browser("evidence",
                           input=json.dumps(dict(url=url, host=host, **reader)).encode(), timeout=45)
