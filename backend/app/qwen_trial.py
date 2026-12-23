"""授权的 Qwen 首轮单机实验。只允许固定题号，永不调用主机或业务工具。"""
import argparse
import asyncio
import getpass
import hashlib
import math
import re
import sqlite3
import statistics
import sys
import time
from contextlib import closing
from pathlib import Path

from . import qwen_transport as transport
from .qwen_contract import A, C, M, L, BUDGET, CALLS, CASES, HOST, MODEL, RESERVE, payload, score
from .qwen_transport import Blocked
from .qwen_contract import ESSENTIALS, PS_TOOL

ROOT = Path(__file__).resolve().parents[2] / ".local" / "qwen-m42"
SIGNATURE = hashlib.sha256(b"".join(payload(i) for i in range(len(CASES)))).hexdigest()
# 绑定首次实测记录，不能跟随新语料或其他 invalid 自动变更。
REVIEW_ORIGIN = (1, "invalid", 7116, 509, 14, 2069, "",
                 "6aa215d281b49cf8de3ced58d8c9c8902dd488e98692b30452c4e33f62be1609")
DIAGNOSTICS = frozenset({
    "choices_shape", "message", "legacy_function_call", "stop_with_calls", "stop_text", "stop_empty",
    "length", "finish_other", "mixed_content", "calls_shape", "call_shape",
    "index_invalid", "call_fields", "function_fields", "unknown_tool", "arguments_type",
    "arguments_not_empty_object", "arguments_json", "tool_policy", "tools_indexed", "tools_plain", "stream_complete", "stream_invalid",
})


def ledger(directory, *, readonly=False, existing=False):
    """只用独立 SQLite 文件作本机计数器，不连接 SmartOps 数据库。目录已存在时禁止自动重建。"""
    first = False
    if not readonly and not existing:
        directory.parent.mkdir(parents=True, exist_ok=True)
        try:
            directory.mkdir(mode=0o700)
            first = True
        except FileExistsError:
            pass
    path = directory / "attempts.sqlite3"
    if (directory.parent.is_symlink() or directory.parent.is_junction()
            or directory.is_symlink() or directory.is_junction() or path.is_symlink()):
        raise Blocked("实验账本路径不安全。")
    mode = "ro" if readonly else "rwc" if first else "rw"
    db = sqlite3.connect(path.as_uri()+"?mode="+mode, uri=True, timeout=2)
    try:
        if not readonly:
            db.execute("PRAGMA synchronous=FULL")
        if first:
            db.execute("""CREATE TABLE attempts(
                seq INTEGER PRIMARY KEY, stamp TEXT DEFAULT CURRENT_TIMESTAMP,
                signature TEXT NOT NULL, state TEXT NOT NULL, units INTEGER NOT NULL,
                prompt INTEGER, completion INTEGER, ms INTEGER, tools TEXT)""")
            db.commit()
        return db
    except Exception:
        db.close()
        raise


def rows(db):
    entries = db.execute("SELECT seq,state,units,prompt,completion,ms,tools,signature FROM attempts ORDER BY seq").fetchall()
    for seq, record in enumerate(entries, 1):
        if (record[0] != seq or record[-1] != SIGNATURE or not 0 < record[2] <= RESERVE
                or record[1] not in ("pending", "match", "mismatch", "invalid")):
            raise Blocked("账本或语料版本不一致，请核验原记录。")
    return entries


def check(entries):
    if any(row[1] in ("pending", "invalid") for row in entries):
        raise Blocked("存在未结算请求或非法工具响应。请先核对账单与实验记录，禁止自动重试。")
    check_budget(entries)


def check_budget(entries):
    if len(entries) >= CALLS or sum(row[2] for row in entries)+RESERVE > BUDGET:
        raise Blocked("已达调用次数或费用上限。")


def check_review(db, entries):
    if entries != [REVIEW_ORIGIN] or db.execute(
            "SELECT 1 FROM sqlite_master WHERE name IN ('trial_review','diagnostics')").fetchone():
        raise Blocked("复核资格不符或已使用。保留原记录，禁止重试。")
    check_budget(entries)


def verify_batch(db, entries):
    """精确绑定两条历史记录；后续只认可已提交且匹配的固定前缀。"""
    if not 2 <= len(entries) <= 5 or entries[:2] != [REVIEW_ORIGIN,
            (2,"match",7116,509,14,447,A,SIGNATURE)]:
        raise Blocked("历史记录不匹配，禁止继续。")
    if db.execute("SELECT original_seq,retry_seq,case_no,host,signature,original_units FROM trial_review").fetchall() != [
            (1,2,1,HOST,SIGNATURE,7116)]:
        raise Blocked("缺少复核证据。")
    codes = dict(db.execute("SELECT seq,code FROM diagnostics"))
    if codes.get(2) != "tools_indexed":
        raise Blocked("复核协议不匹配。")
    for row, (index, expected) in zip(entries[2:], ESSENTIALS):
        seq, state, units, prompt, completion, _, names, _ = row
        evidence = db.execute("SELECT question,body FROM essential_cases WHERE seq=?", (seq,)).fetchone()
        if (state != "match" or names != ",".join(expected) or units != prompt*12+completion*72
                or codes.get(seq) not in (("tools_plain","tools_indexed") if expected else ("stop_text",))
                or evidence != (index+1,hashlib.sha256(payload(index,expanded=True)).hexdigest())):
            raise Blocked("批次未通过，禁止重试。")


def check_web_ps(db):
    """第 3 次保留原判分。此授权仅用于一次独立 Web 进程清单，不能恢复批量。"""
    entries = rows(db)
    if len(entries) != 3 or entries[2] != (3,"mismatch",8916,569,29,706,A+","+M,SIGNATURE):
        raise Blocked("Web 单题已使用或历史不一致。禁止重试。")
    verify_batch(db, entries[:2])
    if (db.execute("SELECT seq,question,body FROM essential_cases").fetchall() !=
            [(3,5,hashlib.sha256(payload(4,expanded=True)).hexdigest())]
            or db.execute("SELECT code FROM diagnostics WHERE seq=3").fetchone() != ("tools_indexed",)):
        raise Blocked("缺少第 3 次协议记录。")
    check_budget(entries)


async def web_ps(db, key):
    """不接收 Web 文本，固定使用合成第 18 题。对端校验后原子预占。"""
    check_web_ps(db)
    started = time.perf_counter()
    async with asyncio.timeout(25):
        async with transport.connect() as (reader,writer):
            with db:
                db.execute("BEGIN IMMEDIATE")
                check_web_ps(db)
                db.execute("INSERT INTO essential_cases VALUES(4,18,?)",
                           (hashlib.sha256(payload(17,expanded=True)).hexdigest(),))
                db.execute("INSERT INTO attempts(seq,signature,state,units) VALUES(4,?,'pending',?)",
                           (SIGNATURE,RESERVE))
            raw = await transport.exchange(reader,writer,key,17,expanded=True)
    result = score(17,raw,expanded=True)
    elapsed = round((time.perf_counter()-started)*1000)
    settle(db,4,result,elapsed)
    print(f"04 Web {result.state} · {display(result.state,','.join(result.selected))} · "
          f"{result.diagnostic} · {elapsed} ms · {result.cost/1e7:.7f} 元")
    summary(rows(db), reviewed=True)
    if result.state != "match" or result.selected != (PS_TOOL,):
        raise Blocked("模型没有单独提议进程清单，拒绝派发。")
    return PS_TOOL


def reserve(db, seq, *, review=False, batch=False):
    """发送前独占写入并落盘。并发、断电、计量丢失都不能自动释放已占用的名额。"""
    with db:
        db.execute("BEGIN IMMEDIATE")
        entries = rows(db)
        if batch:
            verify_batch(db, entries)
            check_budget(entries)
            if not 3 <= seq <= 5 or seq != len(entries)+1:
                raise Blocked("该题已经占用。")
            index = ESSENTIALS[seq-3][0]
            db.execute("CREATE TABLE IF NOT EXISTS essential_cases(seq INTEGER PRIMARY KEY, question INTEGER, body TEXT)")
            db.execute("INSERT INTO essential_cases VALUES(?,?,?)",
                       (seq,index+1,hashlib.sha256(payload(index,expanded=True)).hexdigest()))
        elif review:
            check_review(db, entries)
            # 一次性授权与 pending 同事务提交。提交后即使掉电也不自动释放。
            db.execute("""CREATE TABLE trial_review(
                original_seq INTEGER PRIMARY KEY CHECK(original_seq=1),
                retry_seq INTEGER UNIQUE NOT NULL CHECK(retry_seq=2),
                case_no INTEGER NOT NULL CHECK(case_no=1),
                stamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                host TEXT NOT NULL, signature TEXT NOT NULL, original_units INTEGER NOT NULL)""")
            db.execute("INSERT INTO trial_review(original_seq,retry_seq,case_no,host,signature,original_units) "
                       "VALUES (1,2,1,?,?,?)", (HOST, SIGNATURE, entries[0][2]))
        else:
            check(entries)
        if len(entries)+1 != seq:
            raise Blocked("其他进程已使用该次名额。")
        db.execute("INSERT INTO attempts(seq,signature,state,units) VALUES (?,?,'pending',?)",
                   (seq, SIGNATURE, RESERVE))


def settle(db, seq, result, elapsed):
    if result.diagnostic and result.diagnostic not in DIAGNOSTICS:
        raise Blocked("未知诊断分类，保留预占。")
    with db:
        updated = db.execute("""UPDATE attempts SET state=?,units=?,prompt=?,completion=?,ms=?,tools=?
            WHERE seq=? AND state='pending'""", (result.state, result.cost, result.prompt, result.completion,
            elapsed, ",".join(result.selected), seq))
        if updated.rowcount != 1:
            raise Blocked("不能重复结算。")
        # 仅随未来的合法结算追加分类。历史行没有字段证据，禁止回填推测。
        if result.diagnostic:
            db.execute("CREATE TABLE IF NOT EXISTS diagnostics(seq INTEGER PRIMARY KEY, code TEXT NOT NULL)")
            db.execute("INSERT INTO diagnostics VALUES (?,?)", (seq, result.diagnostic))


def display(state, tools):
    if state == "invalid":
        return "提议未通过校验"
    if state == "pending":
        return "未结算"
    if not tools:
        return "无调用"
    return tools if all(t in (A, C, M, L, PS_TOOL, "get_disk_usage", "get_memory_usage", "list_listening_ports", "get_uptime") for t in tools.split(",")) else "记录异常"


def summary(entries, *, reviewed=False):
    done = [r for r in entries if r[1] != "pending"]
    elapsed = sorted(r[5] for r in done)
    print(f"累计占用 {len(entries)}/{CALLS} 次，按原价估算含预占 {sum(r[2] for r in entries)/1e7:.7f} 元，上限 1 元。")
    if reviewed:
        print("第 2 次为第 1 题独立复核，保留原失败记录。普通批量入口仍暂停。")
        return
    if done:
        print(f"集合匹配 {sum(r[1]=='match' for r in done)}/{len(done)}，"
              f"输入 {sum(r[3] for r in done)}，输出 {sum(r[4] for r in done)} tokens，"
              f"中位数 {statistics.median(elapsed)} ms，P95 {elapsed[math.ceil(.95*len(done))-1]} ms。")
        groups = [done[i::len(CASES)] for i in range(len(CASES))]
        complete = [g for g in groups if len(g) == 3]
        if complete:
            stable = sum(len({r[6] for r in g}) == 1 and all(r[1] != "invalid" for r in g)
                         for g in complete)
            print(f"三轮工具集合一致 {stable}/{len(complete)} 题（一致性与选对率独立）。")
        negative = [r for r in done if not CASES[(r[0]-1) % len(CASES)][1]]
        if negative:
            print(f"应不选工具的题中，未调用 {sum(r[1]=='match' for r in negative)}/{len(negative)} 次。")
    if any(r[1] in ("pending", "invalid") for r in entries):
        print("已暂停。不要清除或重建账本。")


async def attempt(db, seq, key, *, review=False, batch=False):
    index = ESSENTIALS[seq-3][0] if batch else 0 if review else (seq-1) % len(CASES)
    started = time.perf_counter()
    async with asyncio.timeout(25):
        async with transport.connect() as (reader, writer):
            reserve(db, seq, review=review, batch=batch)
            if batch:
                raw = await transport.exchange(reader, writer, key, index, expanded=True)
            else:
                raw = await transport.exchange(reader, writer, key, index)
    result = score(index, raw, expanded=batch)
    elapsed = round((time.perf_counter()-started)*1000)
    settle(db, seq, result, elapsed)
    print(f"{seq:02d} 题 {index+1:02d} {result.state} · {display(result.state, ','.join(result.selected))}"
          f" · {result.diagnostic}"
          f" · {elapsed} ms · {result.cost/1e7:.7f} 元 · 输入 {result.prompt} 输出 {result.completion} tokens")
    if review and result.state == "match":
        metadata = "带合法 index" if result.diagnostic == "tools_indexed" else "未带 index"
        print(f"单题通过，模型提议 get_alerts，参数为空对象，{metadata}。未执行工具，未启动批量。")
    if result.state == "invalid":
        raise Blocked("发现非法工具响应，停止实验。")
    if (review or batch) and result.state != "match":
        raise Blocked("工具选择不匹配，复核未通过。请勿重试。")


def read_key():
    # 仅在本人 Windows 控制台输入，禁止管道、命令行参数、环境变量和落盘。
    if sys.platform != "win32" or sys.stdin is not sys.__stdin__ or not sys.stdin.isatty():
        raise Blocked("请在本机 Windows 交互式 PowerShell 中操作。")
    key = getpass.getpass("请粘贴北京专用 API Key（输入不回显，回车提交）：").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{12,256}", key):
        raise Blocked("密钥格式异常，未发送。")
    return key


async def run(mode):
    print(f"{MODEL} · 北京 · 当前目标 {HOST} · 仅合成问题和固定提示/工具定义 · 永不执行工具")
    if mode == "Plan":
        for n, (question, expected) in enumerate(CASES, 1):
            print(f"{n:02d} {question} → {','.join(expected) or '无调用'}")
        print(f"每次预占 {RESERVE/1e7:.7f} 元，60 次均按预占计 {60*RESERVE/1e7:.7f} 元。")
        return
    if mode == "Check":
        async with asyncio.timeout(15):
            async with transport.connect():
                print("公网解析、目标地址和 TLS 校验通过。未发送 HTTP 请求。")
        return
    if mode in ("One", "Run"):
        raise Blocked("普通单题和批量调用均已暂停。当前仅授权本人使用 ReviewOne 复核一次。")
    if mode not in ("Status", "ReviewOne", "Essentials"):
        raise Blocked("未知实验模式。")
    if not (ROOT / "attempts.sqlite3").is_file():
        raise Blocked("原实验账本不存在或不可访问。禁止重建。")
    with closing(ledger(ROOT, readonly=mode == "Status", existing=True)) as db:
        entries = rows(db)
        reviewed = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='trial_review'").fetchone())
        summary(entries, reviewed=reviewed)
        if mode == "Status":
            codes = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnostics'").fetchone():
                codes = dict(db.execute("SELECT seq,code FROM diagnostics"))
            for seq, state, _, _, _, ms, tools, _ in entries:
                code = codes.get(seq)
                detail = code if code in DIAGNOSTICS else "无字段记录"
                print(f"{seq:02d} {state} · {display(state, tools)} · {detail} · {ms} ms")
            return
        if mode == "Essentials":
            verify_batch(db, entries)
            if len(entries) != 2:
                raise Blocked("本批次已经开始或结束，禁止重复运行。")
            check_budget(entries)
            for index, expected in ESSENTIALS:
                print(CASES[index][0], "→", expected or "无调用")
        else:
            check_review(db, entries)
            print("本人单次复核 · 使用第 2 个名额重测第 1 题 · 预期 get_alerts · 不自动重试")
        await run("Check")
        key = read_key()
        try:
            if mode == "Essentials":
                for seq in range(3,6):
                    if seq > 3:
                        await asyncio.sleep(1)
                    await attempt(db,seq,key,batch=True)
            else:
                await attempt(db, 2, key, review=True)
        finally:
            del key
            summary(rows(db), reviewed=bool(db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='trial_review'").fetchone()))


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("mode", choices=["Plan", "Check", "LedgerCheck", "Status", "One", "Run", "ReviewOne", "Essentials"])
    mode = parser.parse_args().mode
    try:
        if mode == "LedgerCheck":
            from .course_run import preflight
            preflight()
            print("原账本只读校验通过 · 4/60 次 · 0.0030852/1 元 · invalid、match、mismatch、match · Essentials 暂停")
            return 0
        asyncio.run(run(mode))
    except Blocked as error:
        print(error)
        return 2
    except (Exception, KeyboardInterrupt):
        # 不把请求、密钥、响应正文或底层异常回显到终端。
        print("实验中止，未自动重试。请用 Status 核对预占；若有待结算请核对供应商账单。")
        return 3
    return 0
