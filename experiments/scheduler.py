"""M1 独立归档进程。只登记已提交的根盘样本，不清理原始数据。"""
import argparse
import time
from contextlib import contextmanager

from sqlalchemy import text

from experiments import register_archives as archive

LOCK = "smartops.m1.root-archive"


@contextmanager
def leader():
    # 独占连接跨调度周期持锁。自动提交避免在休眠时持有长事务或旧快照。
    with archive.app_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as lease:
        archive.verify_instance(lease)
        if lease.scalar(text("SELECT GET_LOCK(:name,0)"), {"name": LOCK}) != 1:
            yield None
            return
        try:
            yield lease
        finally:
            try:
                released = lease.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": LOCK})
                if released != 1:
                    raise RuntimeError("lost archive lease")
            except BaseException:
                lease.invalidate()
                raise


def run(once=False):
    failures = 0
    while True:
        try:
            with leader() as lease:
                if lease is None:
                    print("archive worker busy", flush=True)
                    return 2
                while True:
                    if lease.scalar(text("SELECT IS_USED_LOCK(:name)=CONNECTION_ID()"), {"name":LOCK}) != 1:
                        raise RuntimeError("lost archive lease")
                    result = archive.drain()
                    print("registered samples and segments", result, flush=True)
                    if once:
                        return 0
                    failures = 0
                    time.sleep(1 if result[0] == 1000 else 60)
        except Exception as exc:
            failures += 1
            print("archive cycle failed", type(exc).__name__, flush=True)
            if once or failures >= 4:
                return 1
            time.sleep(5 * 2**(failures-1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="one batch, at most 1000 samples")
    try:
        raise SystemExit(run(parser.parse_args().once))
    except KeyboardInterrupt:
        raise SystemExit(130)
