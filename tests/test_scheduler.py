import json
from datetime import datetime, timedelta

import pytest

from nanny.errors import NannyError
from nanny.scheduler import (
    ScheduledTask,
    TaskState,
    next_run_daily,
    next_run_weekly,
    parse_hhmm,
    prev_run_daily,
    prev_run_weekly,
)

MON = datetime(2026, 8, 31, 8, 0)  # 周一 08:00


def test_parse_hhmm():
    assert parse_hhmm("09:00") == (9, 0)
    assert parse_hhmm("23:59") == (23, 59)
    with pytest.raises(NannyError):
        parse_hhmm("9点")
    with pytest.raises(NannyError):
        parse_hhmm("25:00")


def test_next_run_daily():
    assert next_run_daily(MON, 9, 0) == datetime(2026, 8, 31, 9, 0)  # 今天还没到
    assert next_run_daily(MON, 8, 0) == datetime(2026, 9, 1, 8, 0)  # 已过(等于也算过)→ 明天
    assert next_run_daily(MON, 7, 30) == datetime(2026, 9, 1, 7, 30)


def test_next_run_weekly():
    # 周一 08:00,求周二 09:00 → 明天
    assert next_run_weekly(MON, 1, 9, 0) == datetime(2026, 9, 1, 9, 0)
    # 求周一 09:00 → 本周还没到
    assert next_run_weekly(MON, 0, 9, 0) == datetime(2026, 8, 31, 9, 0)
    # 求周一 07:00 → 已过,下周
    assert next_run_weekly(MON, 0, 7, 0) == datetime(2026, 9, 7, 7, 0)


def test_prev_run_is_next_minus_period():
    assert prev_run_daily(MON, 9, 0) == datetime(2026, 8, 30, 9, 0)  # 今天未到 → 上期是昨天
    assert prev_run_daily(MON, 7, 0) == datetime(2026, 8, 31, 7, 0)  # 今天已过 → 上期是今天
    assert prev_run_weekly(MON, 1, 9, 0) == datetime(2026, 8, 25, 9, 0)  # 上周二


def test_task_state_roundtrip(tmp_path):
    st = TaskState(tmp_path / "digest_state.json")
    assert st.get("news") is None
    when = datetime(2026, 8, 31, 9, 0, 3)
    st.set("news", when)
    assert TaskState(tmp_path / "digest_state.json").get("news") == when  # 重新加载仍在
    st2 = TaskState(tmp_path / "digest_state.json")
    st2.set("arxiv-fetch", when)
    assert TaskState(tmp_path / "digest_state.json").get("arxiv-fetch") == when  # 其他键不受影响


def test_task_state_corrupt_timestamp_tolerated(tmp_path):
    p = tmp_path / "digest_state.json"
    p.write_text(json.dumps({"news": "not-a-timestamp", "arxiv-fetch": "2026-08-31T09:00:00"}), encoding="utf-8")
    st = TaskState(p)
    assert st.get("news") is None  # 单键损坏按无状态处理,不抛
    assert st.get("arxiv-fetch") == datetime(2026, 8, 31, 9, 0)  # 其他键不受影响


class FakeMonitor:
    def __init__(self):
        self.notes = []

    def note(self, message):
        self.notes.append(message)


def _task(tmp_path, results, fail=False, monitor=None):
    state = TaskState(tmp_path / "digest_state.json")

    def run():
        results.append(1)
        if fail:
            raise RuntimeError("boom")

    return (
        ScheduledTask("news", lambda now: prev_run_daily(now, 9, 0), run, state, monitor),
        state,
    )


def test_tick_runs_when_period_elapsed(tmp_path):
    results = []
    task, state = _task(tmp_path, results)
    assert task.tick(datetime(2026, 8, 31, 9, 0, 1)) is True  # 过了 09:00 → 执行
    assert results == [1]
    assert task.tick(datetime(2026, 8, 31, 9, 0, 31)) is False  # 同一期不会重复执行
    assert results == [1]


def test_tick_skips_when_already_sent(tmp_path):
    results = []
    task, state = _task(tmp_path, results)
    state.set("news", datetime(2026, 8, 31, 9, 0, 5))  # 本期已发
    assert task.tick(datetime(2026, 8, 31, 10, 0)) is False
    assert results == []
    assert task.tick(datetime(2026, 9, 1, 9, 0, 1)) is True  # 下一期照常


def test_tick_failure_noted_and_skips_period(tmp_path):
    results = []
    m = FakeMonitor()
    task, _ = _task(tmp_path, results, fail=True, monitor=m)
    assert task.tick(datetime(2026, 8, 31, 9, 0, 1)) is False  # 执行失败
    assert m.notes and "执行失败" in m.notes[0]
    assert task.tick(datetime(2026, 8, 31, 9, 1, 0)) is False  # 本期不重试
    assert task.tick(datetime(2026, 9, 1, 9, 0, 1)) is False  # 下一期会试(结果仍失败)


def test_tick_not_due_yet(tmp_path):
    results = []
    task, _ = _task(tmp_path, results)
    assert task.tick(datetime(2026, 8, 31, 8, 59)) is False
    assert results == []
