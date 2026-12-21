"""WSL2 数据经字段校验后直接传给独立 Edge 组件，不模拟平台联调。"""
from pathlib import Path
import json
import subprocess

from app.runtime_contracts import ProcessResult, ServiceResult
from app.security import new_id

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = r"""
from pathlib import Path
from datetime import datetime,timezone
import json, os, subprocess
from smartops_agent.runtime_reader import read
pid = os.getpid()
name = Path('/proc/self/comm').read_text().strip()
units = ['systemd-journald.service','smartops-absent-test.service']
processes = read('processes.list',[name],{'ids':[name]})
processes['items'] = [row for row in processes['items'] if row['pid']==pid]
processes['observed_at'] = datetime.now(timezone.utc).isoformat()
row, = processes['items']
assert row['name']==subprocess.check_output(['ps','-o','comm=','-p',str(pid)],text=True).strip()
assert row['rss'] > 0 and row['cpu'] is not None
services = read('services.status',units,{'ids':units})
services['observed_at'] = datetime.now(timezone.utc).isoformat()
assert services['items'][0]['active']==subprocess.check_output(['/usr/bin/systemctl','is-active',units[0]],text=True).strip()
assert services['items'][1]['availability']=='missing'
print(json.dumps(dict(processes=processes,services=services)))
"""


def test_preview():
    job = subprocess.run(["wsl.exe","-d","Ubantu2","--exec","../.local/agent-linux/bin/python","-B","-"],
                         input=SCRIPT.encode(),cwd=ROOT/"agent",capture_output=True,timeout=20,check=True)
    data = json.loads(job.stdout)
    for key, schema in (("processes",ProcessResult),("services",ServiceResult)):
        model = schema(lease_id=new_id(),**data[key])
        data[key] = model.model_dump(mode="json",exclude={"lease_id"})
    subprocess.run(["node","e2e/runtime-preview.mjs"],input=json.dumps(data).encode(),
                   cwd=ROOT/"frontend",check=True,timeout=45)
