import argparse
import uvicorn

from .database import PRIVATE

if __name__ == "__main__":
    tls = PRIVATE / "tls"
    from .command_model import configure
    from .main import app
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--qwen-user",help="允许请求千问的现有登录名")
    parser.add_argument("--qwen-calls",type=int,help="正式命令助手累计调用上限")
    parser.add_argument("--qwen-fen",type=int,help="正式命令助手累计预算（分）")
    parser.add_argument("--windows-speech",action="store_true",help="开启同机 Windows 离线中文录音")
    parser.add_argument("--qwen-diagnosis",action="store_true",help="允许逐次预览并授权模型分析，和命令提议共享累计预算")
    args = parser.parse_args()
    if args.windows_speech:
        import os
        os.environ["SMARTOPS_LOCAL_SPEECH"] = "1"
    app.state.command_model = configure(args)
    uvicorn.run(app, host="127.0.0.1", port=18000,
                ssl_certfile=str(tls / "server.pem"), ssl_keyfile=str(tls / "server.key"),
                limit_concurrency=24, timeout_keep_alive=5, proxy_headers=False, access_log=False)
