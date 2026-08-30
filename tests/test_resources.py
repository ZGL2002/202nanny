from nanny.resources import AlertEngine, MetricSample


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
