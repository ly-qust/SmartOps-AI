"""手动选择 WSL Ubuntu 实测。此文件不参与默认 pytest 收集。"""
import asyncio
import pytest

from app import runtime_reads as runtime
from tests.test_fixed_ps import exercise
from tests.test_revocation import admin_session
from tests import isolated_essentials, test_qwen_trial


def test_linux(isolated_mysql, admin_session, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime,"CONFIG",tmp_path/"isolated.json")
    page = asyncio.run(exercise(isolated_mysql,admin_session,live=True))
    print("WSL Ubuntu",page["command"],page["started"],page["ended"],
          "exit",page["exit_code"],"rows",len(page["items"]),"truncated",page["truncated"])


def test_simulated_proposals(isolated_mysql, admin_session, tmp_path, monkeypatch):
    # 复用合成账本与内存 HTTP 替身。后续真实运行 WSL 命令，不接触真实实验目录。
    test_qwen_trial.test_essentials(tmp_path,monkeypatch,False)
    isolated_essentials.test_accepted_proposals(isolated_mysql,admin_session,tmp_path,monkeypatch)
    with pytest.raises(isolated_essentials.trial.Blocked):
        isolated_essentials.consume()
