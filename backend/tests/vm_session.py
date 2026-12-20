"""Single authorized VM run against the existing loopback API. No SSH password handling."""
import argparse
import hashlib
import json
import re
import secrets
import shlex
import subprocess
import sys
import threading
from contextlib import closing

from app.database import PRIVATE
from tests.lab_host import find_or_create, login
from tests.live_lab import provision_lab, retire

sys.path.insert(0, str(PRIVATE.parent))
from deploy.vm_lab import REMOTE, RUNTIME, checked_bundle, verify


# A remote Unix socket avoids dependence on the SSH daemon's GatewayPorts policy.
# Terminate TLS only at the real API. Bind the TCP end explicitly inside the guest.
BRIDGE = r"""
import asyncio, os, stat, sys, signal, time, tempfile
blocked_until = 0

def disconnect():
    global blocked_until
    blocked_until = time.monotonic()+4
    print("Verified Ubuntu Linux: simulating 4s bridge interruption")

path = sys.argv[1]
owner = os.lstat(path)
if not stat.S_ISSOCK(owner.st_mode) or owner.st_uid != os.getuid() or owner.st_mode & 0o077:
    raise SystemExit("Forwarded socket is not private")
if sys.platform != "linux" or "microsoft" in os.uname().release.lower():
    raise SystemExit("Expected independent Linux guest")
if not any(line.strip() == "ID=ubuntu" for line in open("/etc/os-release")):
    raise SystemExit("Expected Ubuntu")
print("Verified Ubuntu Linux, private SSH socket")

async def pipe(source, target):
    try:
        while chunk := await asyncio.wait_for(source.read(65536), 30):
            target.write(chunk)
            await target.drain()
    finally:
        target.close()

async def connect(reader, writer):
    try:
        if time.monotonic() < blocked_until:
            return
        back, forward = await asyncio.open_unix_connection(path)
        await asyncio.gather(pipe(reader,forward),pipe(back,writer),return_exceptions=True)
    finally:
        writer.close()

async def run():
    asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, disconnect)
    async with await asyncio.start_server(connect,"127.0.0.1",18443,backlog=8):
        with tempfile.TemporaryDirectory(dir=os.path.expanduser("~"), prefix="smartops-test-") as tmp:
            child = await asyncio.create_subprocess_exec("/bin/sh","-ec",sys.argv[2],cwd=tmp)
            return await asyncio.wait_for(child.wait(), 2050)

raise SystemExit(asyncio.run(run()))
"""


def command(target, acceptance=False):
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.-]*@[a-zA-Z0-9][\w.-]*", target):
        raise ValueError("Expected authorized user@host")
    sock = "/tmp/smartops-m13-" + secrets.token_hex(16) + ".sock"
    ca = hashlib.sha256((PRIVATE/"tls/ca.pem").read_bytes()).hexdigest()
    script = REMOTE.replace("CA_HASH",ca).replace("RUNTIME",RUNTIME)
    if acceptance:
        # 只中断本实验桥接。重启后同一身份继续上报。
        script = script.replace('workspace=$(mktemp -d "$HOME/smartops-m13.XXXXXXXX")','workspace="$PWD"')
        script = script.replace("--duration 660","--duration 29") + """
echo "VM system check: $(nproc) $(awk '/MemTotal/ {print $2}' /proc/meminfo) $(df -B1 --output=size / | tail -1)"
kill -USR1 "$PPID"
"$py" -B -m smartops_agent --run --duration 1800 --url https://127.0.0.1:18443 --ca .local/tls/ca.pem --state-dir "$workspace/identity"
"""
    script = script.replace("IFS= read -r ticket", "echo SMARTOPS_LOOPBACK_READY\nIFS= read -r ticket")
    remote = shlex.join(["python3","-I","-B","-u","-c",BRIDGE,sock,script])
    return ["ssh.exe","-T","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no",
            "-o","ExitOnForwardFailure=yes","-o","ForwardAgent=no","-o","ForwardX11=no",
            "-o","ServerAliveInterval=20","-o","ConnectTimeout=10","-R",
            sock+":127.0.0.1:18000",target,remote]


def run(target, acceptance=False):
    log = PRIVATE / ("m17-session.log" if acceptance else "vm-session.log")

    def note(message):
        print(message, flush=True)
        with log.open("a",encoding="utf8") as stream:
            print(message,file=stream)

    verify("https://127.0.0.1:18000",PRIVATE/"tls/ca.pem")
    verify("https://127.0.0.1:15173",PRIVATE/"tls/ca.pem")
    pack = checked_bundle()
    note("SmartOps Ubuntu VM. Enter SSH password in OpenSSH only.")
    with subprocess.Popen(command(target, acceptance), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as ssh:
        timer = threading.Timer(2100 if acceptance else 900, ssh.kill)
        timer.start()
        created = False
        try:
            for line in ssh.stdout:
                message = line.decode("utf8",errors="replace").strip()
                if message == "SMARTOPS_LOOPBACK_READY":
                    if created:
                        raise RuntimeError("Repeated handshake")
                    note("Verified VM 127.0.0.1:18443. Issuing one-use ticket.")
                    provision_lab()
                    created = True
                    with closing(login(15173)) as client:
                        uid = find_or_create(client, "Ubuntu-VM", "vm")
                        response = client.post(f"hosts/{uid}/enrollments")
                        response.raise_for_status()
                        ticket = response.json()["enrollment"].encode("ascii")
                        client.delete("session").raise_for_status()
                    ssh.stdin.write(ticket+b"\n"+pack)
                    ssh.stdin.close()
                    note("Sent validated agent bundle and public CA via SSH.")
                elif message.startswith(("Verified Ubuntu Linux", "Expected TLS rejection",
                                         "VM HTTPS ready:", ".local/tls/ca.pem:", "VM system check:")):
                    note(message)
                elif message.startswith("Lab directory:"):
                    print(message,flush=True)
                elif message.startswith('{"status":'):
                    note("Linux self-check: "+json.loads(message)["status"])
            code = ssh.wait()
            note(f"SSH completed, status {code}")
            return code if created else 1
        finally:
            timer.cancel()
            if ssh.poll() is None:
                ssh.terminate()
            if created:
                retire()
                note("Temporary test account retired.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--acceptance", action="store_true")
    args = parser.parse_args()
    sys.exit(run(args.target, args.acceptance))
