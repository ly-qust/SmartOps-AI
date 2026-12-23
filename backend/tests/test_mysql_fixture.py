"""隔离库启动诊断与文件边界。所有输入均为测试值。"""
import io
import subprocess
import tarfile

import pytest

from tests import conftest as lab


def test_bootstrap_files(tmp_path):
    names = {"migration_password", "root_password", "bootstrap.sql"}
    for name in names | {"extra", "app_password"}:
        (tmp_path/name).write_bytes(b"sample\n")
    with tarfile.open(fileobj=io.BytesIO(lab.bootstrap_archive(tmp_path))) as tar:
        assert set(tar.getnames()) == names
        assert all(item.mode == 0o400 and item.isfile() for item in tar.getmembers())
    (tmp_path/"bootstrap.sql").write_bytes(b"")
    with pytest.raises(pytest.fail.Exception):
        lab.bootstrap_archive(tmp_path)


@pytest.mark.parametrize("message,hint", [
    ("invalid mount config for type bind", "挂载"),
    ("tmpfs invalid argument", "tmpfs"),
    ("ports are not available", "端口"),
    ("no such image", "摘要"),
    ("open //./pipe/dockerDesktopLinuxEngine", "引擎"),
])
def test_docker_stderr(monkeypatch,message,hint):
    def failed(args, **kwargs):
        assert kwargs["input"] == b"private input"
        return subprocess.CompletedProcess(args,125,b"",
            (message+"\n第二行\npassword=sensitive\n"+"a"*64+"\nlast line").encode())
    monkeypatch.setattr(subprocess,"run",failed)
    with pytest.raises(pytest.fail.Exception) as error:
        lab.docker("run",archive=b"private input")
    msg = str(error.value)
    assert all(item in msg for item in (hint,message,"125","第二行","last line"))
    assert all(item not in msg for item in ("sensitive","private input","a"*64))


def test_live_fixture_is_ephemeral(isolated_mysql,request):
    if isolated_mysql is None:
        pytest.skip("requires --isolated-mysql")
    cid = request.config.stash[lab.TEST_CONTAINER]
    assert lab.running_test(cid)
    assert lab.docker("inspect","--format","{{len .HostConfig.Mounts}}",cid) == "0"
    assert lab.docker("inspect","--format","{{len .HostConfig.Binds}}",cid) == "0"
    lab.docker("exec",cid,"sh","-ec",
               "grep -q ' /var/lib/mysql tmpfs ' /proc/mounts && "
               "grep -q ' /run/test-db tmpfs ' /proc/mounts && "
               "test -r /docker-entrypoint-initdb.d/01-smartops.sql")
