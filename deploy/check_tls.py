"""Run against both local development servers, without changing system trust."""
import json
import socket
import ssl
from pathlib import Path
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

ca = Path(__file__).resolve().parents[1] / ".local/tls/ca.pem"
trusted = ssl.create_default_context(cafile=str(ca))
opener = build_opener(ProxyHandler({}), HTTPSHandler(context=trusted))


def rejection(port, context, host):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=4) as conn:
            with context.wrap_socket(conn, server_hostname=host):
                raise RuntimeError("Invalid TLS peer accepted")
    except ssl.SSLCertVerificationError:
        print(port, "expected TLS rejection", host)


if __name__ == "__main__":
    for port in (18000, 15173):
        rejection(port, ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "127.0.0.1")
        rejection(port, trusted, "wrong.invalid")
        for path, expected in (("live", "alive"), ("ready", "ready")):
            url = f"https://127.0.0.1:{port}/health/{path}"
            with opener.open(url, timeout=5) as response:
                if response.status != 200 or json.load(response) != {"status": expected}:
                    raise RuntimeError(f"Invalid {path} response")
                print(port, path, response.status, expected)
