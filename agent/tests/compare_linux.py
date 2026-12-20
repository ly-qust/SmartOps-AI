"""本地只读交叉核对。Linux 上从 agent 目录运行，不打印地址或设备名称。"""
import os
import subprocess
import time
from pathlib import Path

from smartops_agent.sampler import Sampler


def raw():
    def lines(name):
        return Path("/proc",name).read_text().splitlines()
    mem = {r.split(":")[0]:int(r.split()[1])*1024 for r in lines("meminfo")}
    net = {}
    for line in lines("net/dev")[2:]:
        name, values = line.rsplit(":",1)
        net[name.strip()] = (int(values.split()[0]),int(values.split()[8]))
    blocks = [line.split() for line in lines("diskstats")]
    return dict(cpu=list(map(int,lines("stat")[0].split()[1:9])), mem=mem, net=net,
                blocks={r[2]:(int(r[3]),int(r[7])) for r in blocks},
                uptime=float(lines("uptime")[0].split()[0]),
                load=list(map(float,lines("loadavg")[0].split()[:3])))


def compare():
    sampler = Sampler()
    before = raw()
    initial = sampler.snapshot(5)
    time.sleep(5)
    end = raw()
    sample = sampler.snapshot(5)
    after = raw()
    m,d = sample["metrics"], sample["details"]
    ticks = [b-a for a,b in zip(before["cpu"],end["cpu"])]
    busy = 100*(sum(ticks)-ticks[3]-ticks[4])/sum(ticks)
    assert m["cpu_count"] == len(d["cores"]) == os.sysconf("SC_NPROCESSORS_ONLN")
    assert m["mem_total_bytes"] == end["mem"]["MemTotal"]
    assert m["swap_total_bytes"] == end["mem"]["SwapTotal"]
    assert end["uptime"] <= m["uptime_s"] <= after["uptime"]
    disk = next(r["metrics"] for r in sample["devices"] if r["kind"]=="filesystem")
    size = int(subprocess.check_output(["df","-B1","--output=size","/"]).splitlines()[-1])
    assert disk["fs_total_bytes"] == size
    matched = 0
    for device in sample["devices"]:
        if device["kind"] != "network":
            continue
        key = device["device_key"]
        if key in end["net"] and key in after["net"]:
            for i,field in enumerate(("rx_bytes","tx_bytes")):
                assert end["net"][key][i] <= device["metrics"][field] <= after["net"][key][i]
            matched += 1
    assert matched and initial["metrics"]["cpu_pct"] is None
    common = set(d["blocks"]) & set(end["blocks"])
    assert common
    print("CPU busy Agent/proc", m["cpu_pct"],busy, "cores",m["cpu_count"])
    print("load Agent/proc",[m[k] for k in ("load_1","load_5","load_15")],end["load"])
    print("MemAvailable Agent/proc",m["mem_available_bytes"],end["mem"]["MemAvailable"])
    print("root size",size,"matched NIC counters",matched,"common block names",len(common))
    print("visible processes and connections",d["processes"],d["connections"])


if __name__ == "__main__":
    compare()
