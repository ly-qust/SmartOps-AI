"""Local checks only. Do not open an SSH connection or create any accounts."""
import io
import shlex
import tarfile

import pytest

from tests import vm_session
from deploy import vm_lab


@pytest.mark.parametrize("target",["-oProxyCommand=any","user@host extra","user@host;false"])
def test_invalid_target_rejected(target):
    with pytest.raises(ValueError):
        vm_session.command(target)


def test_loopback_and_host_check(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_session,"PRIVATE",tmp_path)
    (tmp_path/"tls").mkdir()
    (tmp_path/"tls/ca.pem").write_bytes(b"test CA marker")
    args = vm_session.command("test@vm.invalid")
    assert "StrictHostKeyChecking=yes" in args
    assert "ForwardAgent=no" in args
    assert "ExitOnForwardFailure=yes" in args
    assert args[args.index("-R")+1].endswith(".sock:127.0.0.1:18000")
    python, *_, bridge, socket_path, shell = shlex.split(args[-1])
    assert python == "python3" and socket_path.startswith("/tmp/smartops-m13-")
    compile(bridge, "vm-bridge", "exec")
    assert 'connect,"127.0.0.1",18443' in bridge
    assert "--duration 660" in shell and "SMARTOPS_LOOPBACK_READY" in shell


@pytest.mark.parametrize("member",[".local/tls/server.key","httpx/../../escape","psutil/link"])
def test_reject_unexpected_bundle_members(tmp_path, monkeypatch, member):
    monkeypatch.setattr(vm_lab,"PRIVATE",tmp_path)
    with tarfile.open(tmp_path / "vm-lab.tar.gz", "w:gz") as archive:
        info = tarfile.TarInfo(member)
        if member.endswith("link"):
            info.type = tarfile.SYMTYPE
            info.linkname = "../../escape"
        archive.addfile(info,io.BytesIO())
    with pytest.raises(ValueError, match="Unexpected offline|External link"):
        vm_lab.checked_bundle()
