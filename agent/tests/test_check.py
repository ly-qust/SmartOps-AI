import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from smartops_agent import __main__ as cli


def test_other_os(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert cli.self_check()["status"] == "unsupported"


def test_zero_available_and_denied(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(cli.psutil, "cpu_times", lambda: SimpleNamespace(user=0))
    monkeypatch.setattr(cli.psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    monkeypatch.setattr(cli.psutil, "disk_usage", Mock(side_effect=PermissionError))
    monkeypatch.setattr(cli.psutil, "net_io_counters", lambda **kw: {})
    result = cli.self_check()
    assert result["status"] == "partial"
    assert result["checks"] == {
        "cpu": "available", "memory": "available", "root": "denied", "network": "missing"
    }


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_linux_sources():
    assert cli.self_check()["status"] == "ready"
