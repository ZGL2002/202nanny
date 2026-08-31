import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from .errors import NannyError
from .monitor import Monitor


def parse_hhmm(text: str) -> tuple[int, int]:
    """"09:00" → (9, 0);格式或范围非法抛 NannyError。"""
    try:
        hh, mm = text.strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        raise NannyError(f"时间格式应为 HH:MM,收到:{text!r}") from None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise NannyError(f"时间超出合法范围:{text!r}")
    return h, m


def next_run_daily(now: datetime, hh: int, mm: int) -> datetime:
    candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def next_run_weekly(now: datetime, weekday: int, hh: int, mm: int) -> datetime:
    candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    candidate += timedelta(days=(weekday - now.weekday()) % 7)
    if candidate <= now:
        candidate += timedelta(days=7)
    return candidate


def prev_run_daily(now: datetime, hh: int, mm: int) -> datetime:
    return next_run_daily(now, hh, mm) - timedelta(days=1)


def prev_run_weekly(now: datetime, weekday: int, hh: int, mm: int) -> datetime:
    return next_run_weekly(now, weekday, hh, mm) - timedelta(days=7)


class TaskState:
    """任务执行状态持久化;原子写,损坏文件按无状态处理(宁可重发一次也不卡死)。"""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._data: dict[str, str] = {}
        if self._path.exists():
            try:
                self._data = json.loads(self._path.read_text(encoding="utf-8"))
            except Exception:
                self._data = {}

    def get(self, name: str) -> datetime | None:
        raw = self._data.get(name)
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None  # 单键损坏按无状态处理,与加载层的容忍一致

    def set(self, name: str, when: datetime) -> None:
        self._data[name] = when.isoformat()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)


class ScheduledTask:
    """定时任务:到点触发与启动补发统一为"最近一期应发时刻已过且尚未执行"。
    tick 可注入时间单测;线程只负责周期调用 tick,永不退出。"""

    def __init__(
        self,
        name: str,
        prev_time_fn: Callable[[datetime], datetime],
        run_fn: Callable[[], object],
        state: TaskState,
        monitor: Monitor | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        check_interval: float = 30.0,
    ):
        self._name = name
        self._prev_time_fn = prev_time_fn
        self._run_fn = run_fn
        self._state = state
        self._monitor = monitor
        self._sleep = sleep_fn
        self._interval = check_interval
        self._attempted: set[datetime] = set()  # 已尝试过的期(进程内),失败后不重试本期

    def tick(self, now: datetime) -> bool:
        prev = self._prev_time_fn(now)
        last = self._state.get(self._name)
        if now < prev or (last is not None and last >= prev) or prev in self._attempted:
            return False
        if last is None and prev.date() != now.date():
            return False  # 首次运行(无任何记录):只补发当日已到点的期,不回溯更早的历史期
        self._attempted.add(prev)
        try:
            self._run_fn()
        except Exception as e:  # 任务失败只记日志,本期放弃(下一期照常)
            if self._monitor:
                self._monitor.note(f"定时任务 {self._name} 执行失败(本期跳过):{e}")
            return False
        self._state.set(self._name, now)
        return True

    def start(self) -> None:
        def loop() -> None:
            while True:
                try:
                    self.tick(datetime.now())
                except Exception as e:  # tick 自身异常兜底,线程永不退出
                    if self._monitor:
                        self._monitor.note(f"定时任务 {self._name} 调度异常:{e}")
                self._sleep(self._interval)

        threading.Thread(target=loop, daemon=True, name=f"nanny-task-{self._name}").start()
