from nanny.config import Settings
from nanny.resources import AlertEngine, MetricSample, ResourceMonitor


class Clock:
    """可手动拨动的单调时钟,测试冷却逻辑用。"""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def cpu(violated: bool) -> dict[str, MetricSample]:
    return {"cpu": MetricSample("cpu", f"CPU {'96' if violated else '40'}%", violated)}


def test_alert_only_after_consecutive_ticks():
    eng = AlertEngine(confirm_ticks=3, clock=Clock())
    assert eng.feed(cpu(True)) == []
    assert eng.feed(cpu(True)) == []
    evs = eng.feed(cpu(True))
    assert len(evs) == 1
    assert evs[0].kind == "alert" and evs[0].key == "cpu" and "96" in evs[0].detail


def test_streak_reset_by_ok_sample():
    eng = AlertEngine(confirm_ticks=3, clock=Clock())
    assert eng.feed(cpu(True)) == []
    assert eng.feed(cpu(True)) == []
    assert eng.feed(cpu(False)) == []  # 打断连续计数
    assert eng.feed(cpu(True)) == []  # 重新从 1 计
    assert eng.feed(cpu(True)) == []
    evs = eng.feed(cpu(True))  # 第 3 次连续超限才告警
    assert len(evs) == 1 and evs[0].kind == "alert"


def test_recover_emitted_once():
    eng = AlertEngine(confirm_ticks=2, clock=Clock())
    eng.feed(cpu(True))
    eng.feed(cpu(True))  # 告警
    evs = eng.feed(cpu(False))
    assert len(evs) == 1 and evs[0].kind == "recover"
    assert eng.feed(cpu(False)) == []  # 恢复只发一次


def test_no_realert_before_cooldown():
    clock = Clock()
    eng = AlertEngine(confirm_ticks=1, realert_minutes=30, clock=clock)
    eng.feed(cpu(True))  # 立即告警
    clock.t = 29 * 60
    assert eng.feed(cpu(True)) == []  # 未满 30 分钟不重报


def test_realert_after_cooldown():
    clock = Clock()
    eng = AlertEngine(confirm_ticks=1, realert_minutes=30, clock=clock)
    eng.feed(cpu(True))  # 告警,t=0
    clock.t = 31 * 60
    evs = eng.feed(cpu(True))
    assert len(evs) == 1 and evs[0].kind == "alert"  # 冷却期满重报


def test_multiple_metrics_independent():
    eng = AlertEngine(confirm_ticks=1, clock=Clock())
    evs = eng.feed(
        {
            "cpu": MetricSample("cpu", "CPU 96%", True),
            "disk:/": MetricSample("disk:/", "剩余 8%", True),
        }
    )
    assert sorted(e.key for e in evs) == ["cpu", "disk:/"]


class FakeMonitor:
    def __init__(self):
        self.alerts = []
        self.recovers = []
        self.notes = []

    def resource_alert(self, kind, detail):
        self.alerts.append((kind, detail))

    def resource_recovered(self, kind, detail):
        self.recovers.append((kind, detail))

    def note(self, message):
        self.notes.append(message)


def test_run_once_forwards_alert_and_recover():
    m = FakeMonitor()
    s = Settings(monitor_confirm_ticks=1)
    seq = [
        {"cpu": MetricSample("cpu", "CPU 96%", True)},
        {"cpu": MetricSample("cpu", "CPU 40%", False)},
    ]
    it = iter(seq)
    rm = ResourceMonitor(s, m, sample_fn=lambda: next(it))
    rm.run_once()
    assert m.alerts == [("cpu", "CPU 96%")]
    rm.run_once()
    assert m.recovers == [("cpu", "CPU 40%")]


def test_run_once_swallows_sampler_errors():
    def boom():
        raise RuntimeError("boom")

    m = FakeMonitor()
    rm = ResourceMonitor(Settings(), m, sample_fn=boom)
    rm.run_once()  # 不应上抛
    assert m.notes and "boom" in m.notes[0]


def test_sampler_primes_on_first_call():
    """真实 _Sampler 首轮只建立基线(返回空),第二轮才给出指标。"""
    from nanny.resources import _Sampler

    s = Settings(data_dir="/tmp", cpu_alert_percent=0)  # 阈值 0 → CPU 必超限
    sampler = _Sampler(s)
    assert sampler.sample() == {}
    samples = sampler.sample()
    assert "cpu" in samples and samples["cpu"].violated
    assert any(k.startswith("disk:") for k in samples)
    assert "net" in samples
