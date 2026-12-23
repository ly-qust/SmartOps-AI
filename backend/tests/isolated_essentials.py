"""仅显式执行，读回本机已通过的提议，模型进程此时已退出。"""
import asyncio
from contextlib import closing

from app import qwen_trial as trial, runtime_reads as runtime
from tests.test_fixed_ps import exercise
from tests.test_revocation import admin_session


def consume():
    with closing(trial.ledger(trial.ROOT, existing=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        entries = trial.rows(db)
        trial.verify_batch(db, entries)
        if len(entries) != 5 or entries[-1][6] != trial.PS_TOOL or entries[2][6] != trial.M:
            raise trial.Blocked("提议未通过，不派发。")
        db.execute("CREATE TABLE IF NOT EXISTS local_dispatch(seq INTEGER PRIMARY KEY,stamp TEXT DEFAULT CURRENT_TIMESTAMP)")
        if db.execute("SELECT 1 FROM local_dispatch").fetchone():
            raise trial.Blocked("本次联调已经消费，禁止重复执行。")
        db.execute("INSERT INTO local_dispatch(seq) VALUES (5)")


def test_accepted_proposals(isolated_mysql, admin_session, tmp_path, monkeypatch):
    consume()
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"isolated.json")
    page = asyncio.run(exercise(isolated_mysql,admin_session,live=True,question=trial.CASES[17][0]))
    print("已查询隔离主机指标（合成采样）。WSL Ubuntu",page["command"],page["started"],page["ended"],
          "exit",page["exit_code"],"rows",len(page["items"]),"truncated",page["truncated"])
    print("PID PPID")
    for row in page["items"][:10]:
        print(row["pid"],row["ppid"])
