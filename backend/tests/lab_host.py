"""Create or reuse one authorized lab asset, and print only its one-time ticket to a pipe."""
import argparse
import json
import ssl
import sys
from contextlib import closing

import httpx

from app.database import DB_DIR, PRIVATE


def login(port):
    ctx = ssl.create_default_context(cafile=PRIVATE / "tls/ca.pem")
    client = httpx.Client(base_url=f"https://127.0.0.1:{port}/api/v1/",
                          verify=ctx, trust_env=False, timeout=8,
                          headers={"Origin": "https://127.0.0.1:15173"})
    response = client.post("session", json=json.loads((DB_DIR / "lab-admin.json").read_text()))
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client


def find_or_create(client, name, scope):
    response = client.get("hosts", params={"limit": 100})
    response.raise_for_status()
    for host in response.json()["items"]:
        if host["name"] == name:
            if host["scope"] != scope or host["agent_id"]:
                raise SystemExit("Wrong scope or already bound. Use previous state for restart.")
            return host["id"]
    response = client.post("hosts", json={"name": name, "scope": scope, "interval_s": 15})
    response.raise_for_status()
    return response.json()["id"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("name")
    parser.add_argument("scope", choices=("wsl2", "vm"))
    args = parser.parse_args()
    if sys.stdout.isatty():
        raise SystemExit("Pipe output to the agent only")
    with closing(login(args.port)) as http:
        uid = find_or_create(http, args.name, args.scope)
        result = http.post(f"hosts/{uid}/enrollments")
        result.raise_for_status()
        http.delete("session").raise_for_status()
        print(result.json()["enrollment"])
