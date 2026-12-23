"""仅供隔离课程启动器。一次进程一次授权，不能复用 Essentials 或 Web 单题。"""
import asyncio
from contextlib import closing
import hashlib
import os
import sqlite3
import time

from . import qwen_contract as c, qwen_trial as t, qwen_transport as net
from .course_stream import plan, Stream
from .course_tools import COMMANDS, command_proposal
from .qwen_transport import Blocked

DIGEST = "273602142db10eec10538491aef799547a36433e9cc08194bb544c7287a2cd29"
OPERATIONS = {1:"df", 2:"free", 3:"free", 4:"ss", 5:"uptime", 8:"ps"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify(db, previous):
    """以原四条为锚。后续记录必须与本进程已成功结算的前缀逐项一致。"""
    rows = t.rows(db)
    if (len(previous) >= 8 or len(rows) != 4+len(previous) or rows[4:] != previous
            or any(row[1]!="match" for row in previous)
            or rows[2:4] != [(3,"mismatch",8916,569,29,706,c.A+","+c.M,t.SIGNATURE),
                                     (4,"match",7704,rows[3][3],rows[3][4],469,c.PS_TOOL,t.SIGNATURE)]
            or not all(type(x) is int and x>0 for x in rows[3][3:5])
            or rows[3][3]*12+rows[3][4]*72!=7704):
        raise Blocked("历史、暂停状态或本批次顺序不符，禁止重复启动。")
    t.verify_batch(db, rows[:2])
    if (db.execute("SELECT seq,question,body FROM essential_cases ORDER BY seq").fetchall() != [
            (3,5,digest(c.payload(4,expanded=True))), (4,18,digest(c.payload(17,expanded=True)))]
            or db.execute("SELECT seq,code FROM diagnostics WHERE seq IN (3,4) ORDER BY seq").fetchall()
            != [(3,"tools_indexed"),(4,"tools_indexed")]):
        raise Blocked("缺少历史题目或协议证据。")
    if (digest(b"".join(plan(i) for i in range(1,9))) != DIGEST or
            c.RESERVE*8 != 1007616 or c.CALLS != 60 or c.BUDGET != 10000000
            or sum(r[2] for r in rows[:4])+8*c.RESERVE > c.BUDGET):
        raise Blocked("合成报文或预算发生变化。")
    t.check_budget(rows)
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='course_batch'").fetchone()
    if bool(exists) != bool(previous) or (exists and db.execute(
            "SELECT seq,body FROM course_batch ORDER BY seq").fetchall() !=
            [(i+4,digest(plan(i))) for i in range(1,len(previous)+1)]):
        raise Blocked("集中授权已使用或记录不符。")


def preflight():
    """仅检查现有账本的一致快照，不建库、不申请名额、不接触密钥或网络。"""
    try:
        with closing(t.ledger(t.ROOT,readonly=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                raise Blocked("原账本完整性检查失败。")
            verify(db,[])
            # 直接复核旧批次仍被第 3 条拒绝，不调用 reserve 或任何写接口。
            try:
                t.verify_batch(db,t.rows(db))
            except Blocked:
                return
            raise Blocked("历史暂停保护未生效。")
    except PermissionError:
        # 只有访问已失败才诊断目录，避免给正常读账额外增加列目录权限要求。
        try:
            with os.scandir(t.ROOT) as entries:
                next(entries,None)
        except PermissionError:
            raise Blocked("Windows 拒绝列出 .local/qwen-m42，请检查目录 ACL。未读取账本。") from None
        except OSError:
            raise Blocked("原账本目录缺失或不可访问，禁止重建。") from None
        raise Blocked("Windows 拒绝读取 attempts.sqlite3，请检查文件 ACL。") from None
    except sqlite3.Error as error:
        if getattr(error,"sqlite_errorcode",None) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
            raise Blocked("账本正在被锁定，未重试。") from None
        raise Blocked("无法只读打开或校验原 SQLite 账本，请检查文件状态。") from None


def parse(number,raw):
    if number == 6:
        return c.score(15,raw)
    prompt, completion, choices = c.metered(raw)
    try:
        if not isinstance(choices,list) or len(choices)!=1:
            raise ValueError
        op = command_proposal("commands."+OPERATIONS[number]+".v1",choices[0])
        indexed = "index" in choices[0]["message"]["tool_calls"][0]
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return c.Result(prompt,completion,(),"invalid","tool_policy")
    return c.Result(prompt,completion,(COMMANDS[op][0],),"match",
                    "tools_indexed" if indexed else "tools_plain")


async def request(db, previous, number, key, emit):
    if type(number) is not int or number != len(previous)+1:
        raise Blocked("题号不连续。")
    verify(db,previous)
    raw = plan(number)
    stream = Stream()
    parts = 0

    def consume(chunk):
        nonlocal parts
        for delta in stream.feed(chunk):
            parts += 1
            emit(delta)

    start = time.monotonic()
    seq = number+4
    async with asyncio.timeout(25 if number in (1,2,4,5,8) else 35):
        async with net.connect() as (reader,writer):
            # 只在写请求前持短事务。连接中断、解析失败或进程终止均保留 pending。
            with db:
                db.execute("BEGIN IMMEDIATE")
                verify(db,previous)
                if number==1:
                    db.execute("CREATE TABLE course_batch(seq INTEGER PRIMARY KEY,body TEXT NOT NULL)")
                db.execute("INSERT INTO course_batch VALUES(?,?)",(seq,digest(raw)))
                db.execute("INSERT INTO attempts(seq,signature,state,units) VALUES(?,?,'pending',?)",
                           (seq,t.SIGNATURE,c.RESERVE))
            reply = await net._post(reader,writer,key,raw,consume=consume if number==7 else None)
    if number==7:
        a,b = stream.finish()
        result = c.Result(a,b,(),"match","stream_complete") if parts>=2 else c.Result(
            a,b,(),"invalid","stream_invalid")
    else:
        result = parse(number,reply)
    ms = round((time.monotonic()-start)*1000)
    t.settle(db,seq,result,ms)
    rows = t.rows(db)
    print(f"{seq:02} {result.state} {','.join(result.selected)} {result.diagnostic} 增量 {parts} "
          f"{ms} ms 输入 {result.prompt} 输出 {result.completion} 本次 {result.cost/1e7:.7f} 元 "
          f"累计 {len(rows)}/60 {sum(r[2] for r in rows)/1e7:.7f} 元",flush=True)
    if result.state!="match":
        raise Blocked("模型未通过核验，停止本批。")
    previous.append(rows[-1])
    return result.selected
