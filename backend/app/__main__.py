import uvicorn

from .database import PRIVATE

if __name__ == "__main__":
    tls = PRIVATE / "tls"
    uvicorn.run("app.main:app", host="127.0.0.1", port=18000,
                ssl_certfile=str(tls / "server.pem"), ssl_keyfile=str(tls / "server.key"),
                limit_concurrency=24, timeout_keep_alive=5, proxy_headers=False, access_log=False)
