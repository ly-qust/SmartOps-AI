from types import SimpleNamespace

from smartops_agent.sampler import Sampler, cpu_delta, rate, read


def test_counter_states():
    assert rate(None, 5, 1) == (None,"warmup")
    assert rate(4,4,1) == (0,"valid")
    assert rate(4,7,1.5) == (2,"valid")
    assert rate(4,2,1) == (None,"reset")
    assert rate(0,1,0) == (None,"missing")
    ticks=(10,0,10,60,20,0,0,0)
    assert cpu_delta(None,ticks)==(None,"warmup")
    assert cpu_delta((0,)*8,ticks)==(20,"valid")
    assert cpu_delta(ticks,(0,)*8)==(None,"reset")


def test_read_errors():
    for err,state in [(PermissionError,"denied"),(NotImplementedError,"unsupported"),(OSError,"missing")]:
        def fail():
            raise err()
        assert read(fail)==(None,state)


def test_disappearing_nic(monkeypatch):
    nic=SimpleNamespace(bytes_recv=10,bytes_sent=15)
    counters=iter([{"eth1":nic},{},{"eth1":nic}])
    monkeypatch.setattr("smartops_agent.sampler.psutil.net_io_counters",lambda **kw: next(counters))
    sampler=Sampler()
    assert sampler.interfaces()[0]["quality"]["rx_bytes_s"]=="warmup"
    assert sampler.interfaces()[0]["quality"]["rx_bytes_s"]=="missing"
    assert sampler.interfaces()[0]["quality"]["rx_bytes_s"]=="warmup"
