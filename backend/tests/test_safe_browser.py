"""仅用合成哨兵验证失败与正常路径均不转储浏览器请求。"""
from types import SimpleNamespace

import pytest

from tests import safe_browser


@pytest.mark.parametrize("code",[0,1])
def test_no_request_dump(code,monkeypatch,capsys):
    fake = b"cookie: mock-sensitive\nx-csrf-token: mock-sensitive\n"
    run = SimpleNamespace(returncode=code,stderr=fake+b"Web check failed commands.cjs:42",stdout=fake)
    monkeypatch.setattr(safe_browser.subprocess,"run",lambda *a,**kw:run)
    if code:
        with pytest.raises(RuntimeError,match="^Isolated browser failed commands:42$"):
            safe_browser.checked_browser("commands",input=b"",timeout=1)
    else:
        safe_browser.checked_browser("commands",input=b"",timeout=1)
    assert capsys.readouterr()==("","")
