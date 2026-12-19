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
import asyncio, os, stat, sys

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
        back, forward = await asyncio.open_unix_connection(path)
        await asyncio.gather(pipe(reader,forward),pipe(back,writer),return_exceptions=True)
    finally:
        writer.close()

async def run():
    async with await asyncio.start_server(connect,"127.0.0.1",18443,backlog=8):
        child = await asyncio.create_subprocess_exec("/bin/sh","-ec",sys.argv[2])
        return await asyncio.wait_for(child.wait(), 890)

raise SystemExit(asyncio.run(run()))
"""


def command(target):
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.-]*@[a-zA-Z0-9][\w.-]*", target):
        raise ValueError("Expected authorized user@host")
    sock = "/tmp/smartops-m13-" + secrets.token_hex(16) + ".sock"
    ca = hashlib.sha256((PRIVATE/"tls/ca.pem").read_bytes()).hexdigest()
    script = REMOTE.replace("CA_HASH",ca).replace("RUNTIME",RUNTIME)
    script = script.replace("IFS= read -r ticket", "echo SMARTOPS_LOOPBACK_READY\nIFS= read -r ticket")
    remote = shlex.join(["python3","-I","-B","-u","-c",BRIDGE,sock,script])
    return ["ssh.exe","-T","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no",
            "-o","ExitOnForwardFailure=yes","-o","ForwardAgent=no","-o","ForwardX11=no",
            "-o","ServerAliveInterval=20","-o","ConnectTimeout=10","-R",
            sock+":127.0.0.1:18000",target,remote]


def run(target):
    log = PRIVATE / "vm-session.log"

    def note(message):
        print(message, flush=True)
        with log.open("a",encoding="utf8") as stream:
            print(message,file=stream)

    verify("https://127.0.0.1:18000",PRIVATE/"tls/ca.pem")
    verify("https://127.0.0.1:15173",PRIVATE/"tls/ca.pem")
    pack = checked_bundle()
    note("SmartOps M1.3 | Ubuntu VM | 660 seconds. Enter SSH password in OpenSSH only.")
    with subprocess.Popen(command(target), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as ssh:
        timer = threading.Timer(900, ssh.kill)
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
                                         "VM HTTPS ready:", ".local/tls/ca.pem:")):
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
    args = parser.parse_args()
    sys.exit(run(args.target))
