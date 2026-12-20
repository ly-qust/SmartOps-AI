"""Inspect Linux locally or report to one authorized HTTPS origin."""
# 阅读路线：main() 按模式分流。自检与本地采样不连接平台。
# 上报路径：main() → transport.launch() → Reporter.run()，线程在 run() 中启动。
import argparse
import getpass
import json
import sys
import logging
import time

import psutil


# 逐项检查读取能力，返回状态和检查结果。单项失败仍继续检查，便于定位权限或系统限制。
def self_check():
    if not sys.platform.startswith("linux"):
        return {"status": "unsupported", "reason": "linux_required"}
    checks = {
        "cpu": lambda: psutil.cpu_times().user,
        "memory": lambda: psutil.virtual_memory().available,
        "root": lambda: psutil.disk_usage("/").free,
        "network": lambda: psutil.net_io_counters(pernic=True, nowrap=False),
    }
    status = {}
    for key, read in checks.items():
        try:
            value = read()
            status[key] = "available" if value is not None and value != {} else "missing"
        except (PermissionError, psutil.AccessDenied):
            status[key] = "denied"
        except (OSError, psutil.Error, NotImplementedError):
            status[key] = "unavailable"
    ok = all(value == "available" for value in status.values())
    return {"status": "ready" if ok else "partial", "checks": status}


# 解析互斥的命令行模式。返回值交给 SystemExit，参数错误由 argparse 直接终止。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="report local collection capabilities")
    group.add_argument("--sample", action="store_true", help="print real local snapshots")
    group.add_argument("--run", action="store_true",
                       help="send for a bounded interval (0: all snapshots confirmed, "
                            "3: incomplete or no samples, 1: fatal error)")
    parser.add_argument("--count", type=int, default=2)
    parser.add_argument("--interval", type=int, choices=(5, 15, 30, 60), default=15)
    parser.add_argument("--duration", type=int, default=600)
    parser.add_argument("--state-dir")
    parser.add_argument("--ca")
    parser.add_argument("--url")
    parser.add_argument("--enroll-stdin", action="store_true")
    parser.add_argument("--rotate-stdin", action="store_true", help="rotate existing identity before run")
    args = parser.parse_args()
    if not args.check and not sys.platform.startswith("linux"):
        parser.error("Linux required")
    # 本地调试按 --interval 采样，复用同一个 Sampler 才能计算相邻两次读数的差值。
    if args.sample:
        from .sampler import Sampler
        if not 1 <= args.count <= 3600:
            parser.error("count must be 1..3600")
        sampler = Sampler()
        for index in range(args.count):
            if index:
                time.sleep(args.interval)
            print(json.dumps(sampler.snapshot(args.interval), allow_nan=False), flush=True)
        return 0
    # 仅上报模式加载 Linux 文件锁和网络模块。--duration 限制运行时长，采样周期来自设备身份。
    if args.run:
        from .transport import launch
        if not all((args.url, args.ca, args.state_dir)) or not 5 <= args.duration <= 86400:
            parser.error("--url --ca --state-dir required; duration 5..86400 seconds")
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("smartops.agent").setLevel(logging.INFO)
        # 首次注册可从标准输入读取一次性凭证，避免把凭证值暴露在命令行参数中。
        if args.enroll_stdin and args.rotate_stdin:
            parser.error("choose enrollment or rotation")
        ticket = rotation = None
        if args.rotate_stdin or args.enroll_stdin:
            # 管道保持无人值守兼容，直接从终端输入时不回显一次性码。
            secret = (getpass.getpass("One-time code: ") if sys.stdin.isatty()
                      else sys.stdin.readline()).strip()
            if not secret:
                parser.error("missing ticket")
            if args.rotate_stdin:
                rotation = secret
            else:
                ticket = secret
        try:
            return launch(args.state_dir, args.url, args.ca, ticket, args.duration, rotation)
        except Exception as exc:
            logging.error("Agent could not run (%s). Check TLS, identity and storage.", type(exc).__name__)
            return 1
        except KeyboardInterrupt:
            return 130
    result = self_check()
    print(json.dumps(result))
    return 0 if result["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
