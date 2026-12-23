"""隔离 Windows HTTPS 配置页。只使用随机生成的临时值，替换模型传输。"""
import asyncio
import json
import ssl

import httpx
from sqlalchemy import text

from app import command_model as cm, database, runtime_reads as runtime, security as sec
from app.admin import provision
from app.main import app
from app.model_center import Center
from tests.isolated_nginx import api_server, ROOT
from tests.safe_browser import checked_browser
from tests.test_snapshot_concurrency import binding


def test_center(isolated_mysql, monkeypatch, tmp_path):
    assert isolated_mysql is not None and database.DB_PORT != 13306
    account = dict(login="ops-local",password=sec.issue())
    provision(**account)
    with isolated_mysql.begin() as db:
        uid = db.scalar(text("SELECT id FROM users WHERE login='ops-local'"))
        aid,hid,_ = binding(db)
        host = db.scalar(text("SELECT public_id FROM hosts WHERE id=:id"),dict(id=hid))
        agent = db.scalar(text("SELECT public_id FROM agents WHERE id=:id"),dict(id=aid))
        for _ in range(3):
            db.execute(text("""INSERT INTO audit_events(request_id,actor_type,actor_id,action,result,occurred_at)
                VALUES (:rid,'user',:uid,:action,'command',UTC_TIMESTAMP(6))"""),
                dict(rid=sec.new_id(),uid=uid,action=cm.ACTION))
    source = dict(host_id=host,agent_id=agent,readers=[uid])
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"runtime.json")
    runtime.CONFIG.write_text(json.dumps(dict(ps_readers=[source],command_readers=[
        dict(source,operation=k) for k in runtime.COMMANDS if k!=runtime.PS])))
    key = sec.issue()
    sent = []
    def propose(self,message,allowed,before_send):
        asyncio.run(before_send())
        assert self._key == key and message == "这台机器开机多久了？"
        sent.append(True)
        return "commands.uptime.v1",100,12

    monkeypatch.setattr(cm.Provider,"propose",propose)
    monkeypatch.setattr(cm.Provider,"label","模拟模型 · 隔离测试")
    monkeypatch.setattr(cm.qwen_transport,"connect",lambda: (_ for _ in ()).throw(AssertionError()))
    center = Center(tmp_path,account["login"],uid)
    monkeypatch.setattr(app.state,"model_center",center,raising=False)
    monkeypatch.setattr(app.state,"command_model",None,raising=False)
    folder = ROOT/"output/previews/portal"
    folder.mkdir(parents=True,exist_ok=True)
    with api_server(monkeypatch,account) as (url,_):
        checked_browser("models",input=json.dumps(dict(account,url=url,key=key,folder=str(folder))).encode(),timeout=60)
        assert sent==[True] and not center.model.tickets
        assert key.encode() not in center.path.read_bytes()
        restored = Center(tmp_path,account["login"],uid)
        assert restored.model._key==key and restored.options.enabled
        assert Center(tmp_path,account["login"],uid+1).damaged
        tls = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
        with httpx.Client(base_url=url+"/api/v1/",verify=tls,trust_env=False,headers={"Origin":url}) as client:
            path = "model-center"
            assert client.get(path).status_code==401
            login = client.post("session",json=account).raise_for_status().json()
            state = client.get(path).raise_for_status()
            assert key not in state.text and state.json()["used"]==4
            change = dict(password=account["password"],revision=center.revision,action="save",
                          options=dict(state.json()["options"],limit=5,persistent=False),key=sec.issue())
            def post(**extra):
                res = client.post(path,json=dict(change,**extra))
                assert key not in res.text and change["key"] not in res.text and account["password"] not in res.text
                return res.status_code
            assert post()==403
            client.headers["X-CSRF-Token"]=login["csrf"]
            assert post(password=sec.issue())==403
            assert post(base_url="https://invalid.example")==422
            assert post(options=dict(change["options"],limit=8))==422
            assert post(options=state.json()["options"])==409
            with center.model.operation:
                assert post()==409
            assert post()==200
            assert not center.path.exists() and center.model._key==change["key"]
            assert post()==409
            stale = client.post(f"hosts/{host}/command-proposals",json=dict(
                connection_test=change["revision"],question="这台机器开机多久了？",consent=True))
            assert stale.status_code==409 and sent==[True]
            assert post(action="clear",revision=center.revision,options=None,key=None)==200
            assert not center.model and not app.state.command_model and sent==[True]
            with isolated_mysql.begin() as db:
                db.execute(text("UPDATE users SET role='operator' WHERE id=:uid"),dict(uid=uid))
            assert client.get(path).status_code==403
            assert client.post(path,json=dict(change,revision=center.revision)).status_code==403
        center.path.write_bytes(b"broken")
        damaged = Center(tmp_path,account["login"],uid)
        assert damaged.damaged and not damaged.model
