"""Opt-in single-SSH Ubuntu experiment. This never reads an SSH password."""
import argparse
import hashlib
import io
import json
import posixpath
import re
import ssl
import subprocess
import sys
import tarfile
from getpass import getpass
from pathlib import Path
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".local"
RUNTIME = "cpython-3.12.13-linux-x86_64-gnu"
LIBS = ["psutil","httpx","httpcore","certifi","h11","idna","anyio","typing_extensions.py"]


def pack():
    bundle = PRIVATE / "vm-lab.tar.gz"
    # Run from the already-running development WSL distro. Preserve Linux symlinks.
    args = ["wsl.exe","-d","Ubantu2","--","tar","--exclude=__pycache__","--exclude=*.pyc",
            "-czf", ".local/vm-lab.tar.gz", "agent/smartops_agent",".local/tls/ca.pem",
            ".local/python-linux/"+RUNTIME,"-C",".local/agent-linux/lib/python3.12/site-packages",*LIBS]
    subprocess.run(args,check=True,cwd=ROOT)
    paths = subprocess.check_output(["tar","-tzf",str(bundle)],text=True).splitlines()
    for path in paths:
        if (path.startswith("/") or ".." in Path(path).parts or
                not (path.startswith(("agent/smartops_agent/",".local/python-linux/"+RUNTIME+"/"))
                     or path==".local/tls/ca.pem" or path.split("/")[0] in LIBS)):
            raise SystemExit("Unexpected bundle path")
    print("Validated private test bundle:", len(paths), "entries")
    return bundle


def checked_bundle():
    """Read the earlier project pack without starting WSL or trusting stale code."""
    raw = (PRIVATE / "vm-lab.tar.gz").read_bytes()
    local = {p.relative_to(ROOT).as_posix() for p in (ROOT / "agent/smartops_agent").glob("*.py")}
    local.add(".local/tls/ca.pem")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        names = set()
        for entry in archive:
            path = entry.name
            runtime = ".local/python-linux/" + RUNTIME
            if (path in names or path.startswith("/") or ".." in path.split("/") or
                    not (entry.isfile() or entry.isdir() or entry.issym() or entry.islnk()) or
                    not (path in local or path == "agent/smartops_agent" or path == runtime
                         or path.startswith(runtime+"/") or path.split("/")[0] in LIBS)):
                raise ValueError("Unexpected offline bundle member")
            names.add(path)
            if entry.issym() or entry.islnk():
                relative = posixpath.dirname(path) if entry.issym() else ""
                target = posixpath.normpath(posixpath.join(relative, entry.linkname))
                if target.startswith(("/", "../")) or target == "..":
                    raise ValueError("External link in bundle")
            if path in local and (not entry.isfile() or
                    archive.extractfile(entry).read() != (ROOT/path).read_bytes()):
                raise ValueError("Agent or public CA changed. Repack first.")
        if not local.union(LIBS).issubset(names):
            raise ValueError("Incomplete offline bundle")
    return raw


def verify(url, ca):
    opener = build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context(cafile=ca)))
    with opener.open(url+"/health/ready",timeout=5) as reply:
        if json.load(reply) != {"status":"ready"}:
            raise SystemExit("Check API migration first")


# Never interpolate a target, credentials or arbitrary user strings into the command.
REMOTE = """
set -eu
umask 077
test "$(uname -m)" = x86_64
command -v ss >/dev/null
ss -H -ltn 'sport = :18443' | awk '
  $4=="127.0.0.1:18443" { ipv4=1; next }
  $4!="[::1]:18443" { unexpected=1 }
  END { exit (!ipv4 || unexpected) }' || {
  echo "Expected exactly one loopback listener" >&2; exit 1;
}
workspace=$(mktemp -d "$HOME/smartops-m13.XXXXXXXX")
echo "Lab directory: $workspace"
cd "$workspace"
IFS= read -r ticket
tar -xzf -
echo "CA_HASH  .local/tls/ca.pem" | sha256sum -c -
export PYTHONPATH="$PWD/agent:$PWD"
export PYTHONNOUSERSITE=1
py="$PWD/.local/python-linux/RUNTIME/bin/python3.12"
"$py" -B -c 'import ssl, socket, urllib.request as u, json
trusted=ssl.create_default_context(cafile=".local/tls/ca.pem")
for ctx, host in ((ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "127.0.0.1"), (trusted, "wrong.invalid")):
    try:
        with socket.create_connection(("127.0.0.1",18443),timeout=5) as sock:
            with ctx.wrap_socket(sock,server_hostname=host):
                raise SystemExit("TLS verification failed open")
    except ssl.SSLCertVerificationError:
        print("Expected TLS rejection",host)
h=u.build_opener(u.ProxyHandler({}),u.HTTPSHandler(context=trusted))
with h.open("https://127.0.0.1:18443/health/ready",timeout=5) as r:
    if r.status != 200 or json.load(r)["status"] != "ready":
        raise SystemExit("API not ready")
print("VM HTTPS ready: trusted CA and IP SAN")'
"$py" -B -m smartops_agent --check
printf '%s\n' "$ticket" | "$py" -B -m smartops_agent --run --enroll-stdin --duration 660 --url https://127.0.0.1:18443 --ca .local/tls/ca.pem --state-dir "$workspace/identity"
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack-only", action="store_true")
    parser.add_argument("--port", type=int, default=18000)
    args = parser.parse_args()
    bundle = pack()
    if args.pack_only:
        return
    if not 1 <= args.port <= 65535:
        parser.error("invalid API port")
    if input("Confirm authorized VM and sshd GatewayPorts=no/clientspecified [yes]: ") != "yes":
        raise SystemExit("No forwarding requested")
    target = input("Authorized SSH user@host: ").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.-]*@[a-zA-Z0-9][\w.-]*",target):
        raise SystemExit("Invalid SSH target")
    ca = PRIVATE / "tls/ca.pem"
    verify(f"https://127.0.0.1:{args.port}",ca)
    ticket = getpass("VM one-time enrollment code (never send via chat): ")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}",ticket):
        raise SystemExit("Invalid enrollment code")
    command = REMOTE.replace("CA_HASH",hashlib.sha256(ca.read_bytes()).hexdigest()).replace("RUNTIME",RUNTIME)
    args = ["ssh","-T","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no",
            "-o","ExitOnForwardFailure=yes","-o","ForwardAgent=no","-o","ServerAliveInterval=20",
            "-R",f"127.0.0.1:18443:127.0.0.1:{args.port}",target,command]
    result = subprocess.run(args, input=ticket.encode()+b"\n"+bundle.read_bytes(),timeout=900)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
