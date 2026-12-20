"""本地校验私有出口配置。只有显式 --apply 才原子替换生效文件。"""
import argparse
import os
from pathlib import Path
import tempfile

from . import egress


def install(path,apply=False):
    try:
        payload = path.read_bytes()
        candidate = egress.Policy.model_validate_json(payload)
        if apply:
            target = egress.CONFIG
            output = tempfile.NamedTemporaryFile(dir=target.parent,delete=False)
            try:
                with output:
                    output.write(payload)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(output.name,target)
            except BaseException:
                Path(output.name).unlink(missing_ok=True)
                raise
    except (OSError,ValueError):
        raise SystemExit("Invalid site configuration or private directory. No replacement.") from None
    print("Applied" if apply else "Validated",len(candidate.targets),"targets",len(candidate.mail),"mail routes")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate",type=Path)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    install(args.candidate,args.apply)
