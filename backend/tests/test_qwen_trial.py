"""所有外部连接均替换为本机 TLS 或内存对象。不得读取真实 Key 或正式实验账本。"""
import asyncio
import codecs
import json
import secrets
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app import database, qwen_contract as contract, qwen_trial as trial, qwen_transport as transport
from tests.test_sites import server
from app.function_calling import parse, InvalidProposal


def test_launcher_encoding_for_windows_powershell_51():
    # Windows PowerShell 5.1 在中文系统上默认用 CP936 解码无 BOM 脚本。
    script = Path(__file__).resolve().parents[2] / "deploy" / "qwen-trial.ps1"
    raw = script.read_bytes()
    assert raw.isascii() or raw.startswith(codecs.BOM_UTF8)
    raw.decode("utf-8-sig")


def response(name=contract.A):
    message = {"role":"assistant", "content":"clarify"}
    if name:
        message = dict(role="assistant", content=None, tool_calls=[dict(
            id="fixture", type="function", function=dict(name=name, arguments="{}"))])
    return dict(model=contract.MODEL, choices=[dict(message=message, finish_reason="tool_calls" if name else "stop")],
                usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120))


def test_only_synthetic():
    assert contract.HOST == "cn-beijing.maas.qianwenaiapi.com"
    assert contract.PATH == "/compatible-mode/v1/chat/completions"
    assert trial.SIGNATURE == "6aa215d281b49cf8de3ced58d8c9c8902dd488e98692b30452c4e33f62be1609"
    assert len(contract.CASES) == 20
    for i, (question, expected) in enumerate(contract.CASES):
        request = json.loads(contract.payload(i))
        assert set(request) == {"messages","tools","model","stream","tool_choice","enable_thinking",
                                "parallel_tool_calls","max_tokens"}
        assert request["messages"] == [{"role":"system","content":contract.SYSTEM},{"role":"user","content":question}]
        assert request["model"] == "qwen3.6-flash-2026-04-16"
        assert request["tool_choice"] == "auto" and not request["enable_thinking"]
        assert request["max_tokens"] == 384 and not request["stream"]
        assert {t["function"]["name"] for t in request["tools"]} == {
            "get_alerts","get_service_checks","get_metrics_history","get_logs"}
        assert all(not t["function"]["parameters"]["properties"] for t in request["tools"])
    for invalid in (-1, True, 20, "question"):
        with pytest.raises(ValueError):
            contract.payload(invalid)


@pytest.mark.parametrize("fail", [True, False])
def test_essentials(tmp_path,monkeypatch,fail):
    root = tmp_path/"trial"
    seed_failure(root)
    with closing(trial.ledger(root)) as db:
        trial.reserve(db,2,review=True)
        trial.settle(db,2,contract.Result(509,14,(contract.A,),"match","tools_indexed"),447)
    sent = []

    @asynccontextmanager
    async def connect():
        yield None,None

    async def exchange(reader,writer,key,index,*,expanded):
        assert expanded
        sent.append(index)
        request = json.loads(contract.payload(index,expanded=True))
        assert request["tools"][-1]["function"]["name"] == "list_processes"
        assert request["messages"][-1]["content"] == contract.CASES[index][0]
        name = {4:contract.M,18:None,17:contract.PS_TOOL}[index]
        return json.dumps(response("shell" if fail else name)).encode()

    monkeypatch.setattr(trial,"ROOT",root)
    monkeypatch.setattr(transport,"connect",connect)
    monkeypatch.setattr(transport,"exchange",exchange)
    monkeypatch.setattr(trial,"read_key",lambda:secrets.token_urlsafe(24))
    if fail:
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.run("Essentials"))
    else:
        asyncio.run(trial.run("Essentials"))
    with pytest.raises(trial.Blocked):
        asyncio.run(trial.run("Essentials"))
    assert sent == ([4] if fail else [4,18,17])
    with closing(trial.ledger(root,readonly=True)) as db:
        records = trial.rows(db)
        assert records[0] == trial.REVIEW_ORIGIN
        assert len(records) == 2+len(sent)
        if not fail:
            trial.verify_batch(db,records)


@pytest.mark.parametrize("ip", ["198.18.0.3","127.0.0.1","10.0.0.1","169.254.169.254",
                                "0.0.0.0","224.0.0.1","::1","::ffff:127.0.0.1","fe80::1","fd00::1"])
def test_mixed_dns_blocked(ip):
    def record(address):
        return (socket.AF_INET6 if ":" in address else socket.AF_INET, 1, 6, "", (address,443))
    valid = record("1.1.1.1")
    assert transport.public_addresses([valid]) == [(socket.AF_INET,"1.1.1.1")]
    with pytest.raises(transport.Blocked):
        transport.public_addresses([valid,record(ip)])


def test_scoring():
    def score(index, name):
        return contract.score(index, json.dumps(response(name)).encode())
    assert score(0, contract.A).cost == 2640
    assert score(0, contract.A).state == "match"
    assert score(16, None).state == "match"
    assert score(0, None).state == "mismatch"
    assert score(0, "shell").state == "invalid"
    assert score(0, contract.L).state == "invalid"
    for invalid in (dict(model="other"), dict(usage=None), dict(usage={}),
                    dict(usage=dict(prompt_tokens=9000,completion_tokens=1,total_tokens=9001)),
                    dict(usage=dict(prompt_tokens=1,completion_tokens=385,total_tokens=386)),
                    dict(usage=dict(prompt_tokens=True,completion_tokens=1,total_tokens=2))):
        with pytest.raises((ValueError, KeyError, TypeError)):
            contract.score(0, json.dumps(dict(response(), **invalid)).encode())


@pytest.mark.parametrize("choices", [None, [], [None], {}, [{}, {}]])
def test_bad_choices_with_known_usage(choices):
    result = contract.score(0, json.dumps(dict(response(), choices=choices)).encode())
    assert result == contract.Result(100, 20, (), "invalid", "choices_shape")
    assert result.diagnostic in trial.DIAGNOSTICS


def test_qwen_index_only_in_trial():
    # 仅按官方字段合成，不代表第一条真实报文。
    r = response()
    r["usage"] = dict(prompt_tokens=509, completion_tokens=14, total_tokens=523)
    calls = r["choices"][0]["message"]["tool_calls"]
    calls[0]["index"] = 0
    raw = json.dumps(r).encode()
    with pytest.raises(InvalidProposal):
        parse(raw)
    result = contract.score(0, raw)
    assert result == contract.Result(509, 14, (contract.A,), "match", "tools_indexed")
    assert result.cost == 7116
    calls.append(dict(index=1, type="function", function=dict(name=contract.M, arguments="{}")))
    assert contract.score(12, json.dumps(r).encode()).state == "match"
    for change in (dict(index=0), dict(index=True), dict(index=2), dict(index=1.0),
                   dict(index=None), dict(index="1"), dict(index=-1)):
        calls[1].update(change)
        assert contract.score(12, json.dumps(r).encode()).state == "invalid"
    del calls[1]["index"]
    assert contract.score(12, json.dumps(r).encode()).diagnostic == "index_invalid"


@pytest.mark.parametrize("level,patch,code", [
    ("choice", {"finish_reason":"stop"}, "stop_with_calls"),
    ("choice", {"finish_reason":"length"}, "length"),
    ("message", {"content":"text"}, "mixed_content"),
    ("message", {"function_call":{}}, "legacy_function_call"),
    ("message", {"tool_calls":[]}, "calls_shape"),
    ("call", {"extra":1}, "call_fields"),
    ("function", {"extra":1}, "function_fields"),
    ("function", {"arguments":{}}, "arguments_type"),
    ("function", {"arguments":""}, "arguments_json"),
    ("function", {"arguments":'{"a":1,"a":2}'}, "arguments_json"),
    ("function", {"arguments":'{"host":1}'}, "arguments_not_empty_object"),
    ("function", {"name":"shell"}, "unknown_tool"),
    ("function", {"name":contract.L}, "tool_policy"),
])
def test_index_does_not_bypass_policy(level, patch, code):
    r = response()
    choice = r["choices"][0]
    message = choice["message"]
    call = message["tool_calls"][0]
    call["index"] = 0
    targets = dict(choice=choice, message=message, call=call, function=call["function"])
    targets[level].update(patch)
    result = contract.score(0, json.dumps(r).encode())
    assert result.state == "invalid" and result.selected == ()
    assert result.diagnostic == code and code in trial.DIAGNOSTICS


@pytest.mark.parametrize("historical", [True, False])
def test_invalid_remains_paused(tmp_path, monkeypatch, capsys, historical):
    root = tmp_path/"trial"
    monkeypatch.setattr(trial, "ROOT", root)
    monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("key"))
    monkeypatch.setattr(transport, "connect", lambda: pytest.fail("network"))
    marker = secrets.token_urlsafe(24)
    with closing(trial.ledger(root)) as db:
        trial.reserve(db, 1)
        if historical:
            result = contract.Result(509, 14, (), "invalid")
        else:
            result = contract.score(0, json.dumps(response(marker)).encode())
        trial.settle(db, 1, result, 2069)
        with pytest.raises(trial.Blocked):
            trial.reserve(db, 2)
    path = root/"attempts.sqlite3"
    before = path.read_bytes()
    asyncio.run(trial.run("Status"))
    for mode in ("One","Run"):
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.run(mode))
    output = capsys.readouterr().out
    assert ("无字段记录" if historical else "unknown_tool") in output
    assert "提议未通过校验" in output and "无调用" not in output
    assert marker not in output and marker.encode() not in before
    assert path.read_bytes() == before


def test_budget_restart_and_concurrency(tmp_path, capsys):
    path = tmp_path/"trial"
    with closing(trial.ledger(path)) as db:
        assert trial.rows(db) == []

    def compete(_):
        with closing(trial.ledger(path)) as db:
            try:
                trial.reserve(db, 1)
                return 1
            except trial.Blocked:
                return 0

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(compete, range(4))) == 1
    with closing(trial.ledger(path)) as db:
        with pytest.raises(trial.Blocked):
            trial.reserve(db, 2)
        worst = contract.Result(8192,384,(),"mismatch")
        trial.settle(db,1,worst,10)
        with pytest.raises(trial.Blocked):
            trial.settle(db,1,worst,10)
        for seq in range(2,61):
            trial.reserve(db, seq)
            trial.settle(db,seq,worst,1)
        assert sum(r[2] for r in trial.rows(db)) == 7557120
        trial.summary(trial.rows(db))
        assert "20/20" in capsys.readouterr().out
        with pytest.raises(trial.Blocked):
            trial.reserve(db,61)


def test_cost_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(trial,"BUDGET",contract.RESERVE-1)
    with closing(trial.ledger(tmp_path/"trial")) as db:
        with pytest.raises(trial.Blocked):
            trial.reserve(db,1)
        assert not trial.rows(db)


def seed_failure(root):
    with closing(trial.ledger(root)) as db:
        trial.reserve(db, 1)
        trial.settle(db, 1, contract.Result(509, 14, (), "invalid"), 2069)
        assert trial.rows(db) == [trial.REVIEW_ORIGIN]


@pytest.mark.parametrize("name", [contract.PS_TOOL,contract.A,"shell","interrupt"])
def test_web_single_slot(tmp_path,monkeypatch,name):
    path = tmp_path/"trial"
    seed_failure(path)
    sent = []
    @asynccontextmanager
    async def connect():
        yield None,None
    async def exchange(reader,writer,key,index,*,expanded):
        sent.append(index)
        assert expanded and index == 17
        assert json.loads(contract.payload(index,expanded=True))["messages"][1]["content"] == "列出所有进程。"
        with closing(trial.ledger(path,existing=True)) as other:
            with pytest.raises(trial.Blocked):
                await trial.web_ps(other,"fixture")
        if name == "interrupt":
            raise TimeoutError
        return json.dumps(response(name)).encode()
    monkeypatch.setattr(transport,"connect",connect)
    monkeypatch.setattr(transport,"exchange",exchange)
    with closing(trial.ledger(path)) as db:
        trial.reserve(db,2,review=True)
        trial.settle(db,2,contract.Result(509,14,(contract.A,),"match","tools_indexed"),447)
        trial.reserve(db,3,batch=True)
        trial.settle(db,3,contract.Result(569,29,(contract.A,contract.M),"mismatch","tools_indexed"),706)
        original = trial.rows(db)
        with pytest.raises(trial.Blocked):
            trial.reserve(db,4,batch=True)
        if name == contract.PS_TOOL:
            assert asyncio.run(trial.web_ps(db,"fixture")) == name
        elif name == "interrupt":
            with pytest.raises(TimeoutError):
                asyncio.run(trial.web_ps(db,"fixture"))
            assert trial.rows(db)[-1][1:3] == ("pending",contract.RESERVE)
        else:
            with pytest.raises(trial.Blocked):
                asyncio.run(trial.web_ps(db,"fixture"))
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.web_ps(db,"fixture"))
        assert trial.rows(db)[:3] == original and sent == [17]


def test_missing_ledger_not_rebuilt(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "ROOT", tmp_path/"missing")
    monkeypatch.setattr(transport, "connect", lambda: pytest.fail("network"))
    monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("key"))
    for mode in ("One", "Run", "ReviewOne", "Status"):
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.run(mode))
    assert not trial.ROOT.exists()


def test_no_key_or_reservation_before_preflight(tmp_path, monkeypatch):
    @asynccontextmanager
    async def blocked():
        raise trial.Blocked("DNS")
        yield
    monkeypatch.setattr(transport, "connect", blocked)
    monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("unexpected key prompt"))
    monkeypatch.setattr(trial, "ROOT", tmp_path/"live")
    seed_failure(trial.ROOT)
    with pytest.raises(trial.Blocked, match="DNS"):
        asyncio.run(trial.run("ReviewOne"))
    with closing(trial.ledger(trial.ROOT, readonly=True)) as db:
        trial.check_review(db, trial.rows(db))


@pytest.mark.parametrize("change", [
    "state='pending'", "state='match'", "prompt=508", "completion=13", "units=7115",
    "signature='altered'", "tools='get_alerts'", "ms=2070",
])
def test_review_bound_to_exact_origin(tmp_path, monkeypatch, change):
    monkeypatch.setattr(trial, "ROOT", tmp_path/"trial")
    monkeypatch.setattr(transport, "connect", lambda: pytest.fail("network"))
    monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("key"))
    seed_failure(trial.ROOT)
    with closing(trial.ledger(trial.ROOT)) as db, db:
        db.execute("UPDATE attempts SET " + change)
    with pytest.raises(trial.Blocked):
        asyncio.run(trial.run("ReviewOne"))


def test_review_atomic_limits_and_race(tmp_path, monkeypatch):
    root = tmp_path/"trial"
    seed_failure(root)
    with closing(trial.ledger(root)) as db:
        for field, limit in [("CALLS", 1), ("BUDGET", 7116 + contract.RESERVE - 1)]:
            with monkeypatch.context() as patch:
                patch.setattr(trial, field, limit)
                with pytest.raises(trial.Blocked):
                    trial.reserve(db, 2, review=True)
        with pytest.raises(trial.Blocked):
            trial.reserve(db, 3, review=True)
        trial.check_review(db, trial.rows(db))

    def compete(_):
        with closing(trial.ledger(root, existing=True)) as db:
            try:
                trial.reserve(db, 2, review=True)
                return 1
            except trial.Blocked:
                return 0

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(compete, range(4))) == 1
    with closing(trial.ledger(root, readonly=True)) as db:
        first, second = trial.rows(db)
        assert first == trial.REVIEW_ORIGIN
        assert second[:3] == (2, "pending", contract.RESERVE)
        assert db.execute("SELECT original_seq,retry_seq,case_no,host,signature,original_units "
                          "FROM trial_review").fetchall() == [(1,2,1,contract.HOST,trial.SIGNATURE,7116)]


@pytest.mark.parametrize("outcome", ["timeout", "invalid", "mismatch"])
def test_review_failures_stay_paused(tmp_path, monkeypatch, outcome):
    root = tmp_path/"trial"
    seed_failure(root)
    monkeypatch.setattr(trial, "ROOT", root)
    monkeypatch.setattr(trial, "read_key", lambda: secrets.token_urlsafe(24))
    sent = []

    @asynccontextmanager
    async def connect():
        yield None, None

    async def exchange(reader, writer, key, index):
        sent.append(index)
        with closing(trial.ledger(root, readonly=True)) as db:
            assert trial.rows(db)[1][1] == "pending"
            assert db.execute("SELECT COUNT(*) FROM trial_review").fetchone() == (1,)
        if outcome == "timeout":
            raise TimeoutError
        return json.dumps(response("unknown" if outcome == "invalid" else contract.M)).encode()

    monkeypatch.setattr(transport, "connect", connect)
    monkeypatch.setattr(transport, "exchange", exchange)
    with pytest.raises(TimeoutError if outcome == "timeout" else trial.Blocked):
        asyncio.run(trial.run("ReviewOne"))
    for mode in ("ReviewOne", "One", "Run"):
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.run(mode))
    assert sent == [0]
    with closing(trial.ledger(root, readonly=True)) as db:
        first, second = trial.rows(db)
        assert first == trial.REVIEW_ORIGIN
        assert second[1] == ("pending" if outcome == "timeout" else outcome)


def test_noninteractive_input_refused(monkeypatch):
    monkeypatch.setattr(trial.sys, "stdin", None)
    with pytest.raises(trial.Blocked):
        trial.read_key()


def test_uncertain_stops(tmp_path,monkeypatch):
    @asynccontextmanager
    async def connect():
        yield None,None

    async def interrupted(*args):
        raise TimeoutError

    monkeypatch.setattr(transport,"connect",connect)
    monkeypatch.setattr(transport,"exchange",interrupted)
    with closing(trial.ledger(tmp_path/"trial")) as db:
        with pytest.raises(TimeoutError):
            asyncio.run(trial.attempt(db,1,secrets.token_urlsafe(24)))
        with pytest.raises(trial.Blocked):
            trial.reserve(db,2)


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.calls += 1
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.valid = (self.path == contract.PATH and self.headers["Host"] == contract.HOST
                             and self.headers["Authorization"] == "Bearer "+self.server.marker
                             and raw == contract.payload(0))
        self.send_response(self.server.code)
        self.send_header("Content-Type","application/json")
        self.send_header("Transfer-Encoding","chunked")
        self.end_headers()
        reply = response()
        if self.server.indexed:
            reply["choices"][0]["message"]["tool_calls"][0]["index"] = 0
        raw = json.dumps(reply).encode()
        self.wfile.write(f"{len(raw):x}\r\n".encode()+raw+b"\r\n0\r\n\r\n")


@pytest.mark.parametrize("state", [None, "match", "mismatch"])
def test_non_authorized_ledgers(tmp_path, monkeypatch, state):
    monkeypatch.setattr(trial, "ROOT", tmp_path/"trial")
    monkeypatch.setattr(transport, "connect", lambda: pytest.fail("network"))
    monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("key"))
    with closing(trial.ledger(trial.ROOT)) as db:
        if state:
            trial.reserve(db, 1)
            trial.settle(db, 1, contract.Result(509, 14, (), state), 2069)
    for mode in ("One", "Run", "ReviewOne"):
        with pytest.raises(trial.Blocked):
            asyncio.run(trial.run(mode))


@pytest.mark.parametrize("indexed", [True, False])
def test_loopback_cli(tmp_path, monkeypatch, capsys, indexed):
    marker = secrets.token_urlsafe(32)
    with server(ThreadingHTTPServer,Mock,tls=True) as mock:
        mock.marker = marker
        mock.code = 200
        mock.calls = 0
        mock.indexed = indexed
        @asynccontextmanager
        async def connect():
            ctx = ssl.create_default_context(cafile=str(database.PRIVATE/"tls/ca.pem"))
            reader, writer = await asyncio.open_connection("127.0.0.1",mock.server_port,ssl=ctx)
            try:
                yield reader,writer
            finally:
                writer.close()
                await writer.wait_closed()

        monkeypatch.setattr(transport,"connect",connect)
        monkeypatch.setattr(trial,"read_key",lambda: marker)
        monkeypatch.setattr(trial,"ROOT",tmp_path/"trial")
        seed_failure(trial.ROOT)
        asyncio.run(trial.run("ReviewOne"))
        asyncio.run(trial.run("Status"))
        monkeypatch.setattr(trial, "read_key", lambda: pytest.fail("second key prompt"))
        for retry in ("ReviewOne", "One", "Run"):
            with pytest.raises(trial.Blocked):
                asyncio.run(trial.run(retry))
        assert mock.valid and mock.calls == 1
        with closing(trial.ledger(trial.ROOT)) as db:
            assert trial.rows(db)[-1][1:5] == ("match",2640,100,20)
            assert trial.rows(db)[0] == trial.REVIEW_ORIGIN
        output = capsys.readouterr().out
        assert "02 题 01 match" in output
        assert ("tools_indexed" if indexed else "tools_plain") in output
        assert "2/60" in output and "0.0009756" in output
        assert marker not in output
        assert marker.encode() not in (trial.ROOT/"attempts.sqlite3").read_bytes()


@pytest.mark.parametrize("reply", [
    b"HTTP/1.1 302 Found\r\nLocation: https://example.invalid\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"+b"x"*33000,
])
def test_transport_reject(reply):
    class Writer:
        def write(self, raw):
            pass
        async def drain(self):
            pass

    async def run():
        reader = asyncio.StreamReader()
        reader.feed_data(reply)
        reader.feed_eof()
        await transport.exchange(reader,Writer(),secrets.token_urlsafe(32),0)
    with pytest.raises(trial.Blocked):
        asyncio.run(run())
