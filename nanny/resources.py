import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class MetricSample:
    """一次采样的结论:阈值比较在采样层完成(各指标方向不同),状态机只看 violated。"""

    key: str
    detail: str
    violated: bool


@dataclass
class AlertEvent:
    kind: str  # "alert" | "recover"
    key: str
    detail: str


class AlertEngine:
    """阈值状态机(纯逻辑,可离线单测):连续 confirm_ticks 次超限才告警(边沿触发防轰炸),
    恢复发一次恢复通知,持续异常每 realert_minutes 重报一次。"""

    def __init__(
        self,
        confirm_ticks: int = 3,
        realert_minutes: int = 30,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.confirm_ticks = max(1, confirm_ticks)
        self.realert_seconds = max(0, realert_minutes) * 60
        self._clock = clock
        self._streak: dict[str, int] = {}
        self._alerting: dict[str, bool] = {}
        self._last_alert_at: dict[str, float] = {}

    def feed(self, samples: dict[str, MetricSample]) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        for key, s in samples.items():
            if s.violated:
                self._streak[key] = self._streak.get(key, 0) + 1
                if not self._alerting.get(key):
                    if self._streak[key] >= self.confirm_ticks:
                        self._alerting[key] = True
                        self._last_alert_at[key] = self._clock()
                        events.append(AlertEvent("alert", key, s.detail))
                elif self._clock() - self._last_alert_at.get(key, 0.0) >= self.realert_seconds:
                    self._last_alert_at[key] = self._clock()
                    events.append(AlertEvent("alert", key, s.detail))
            else:
                self._streak[key] = 0
                if self._alerting.get(key):
                    self._alerting[key] = False
                    events.append(AlertEvent("recover", key, s.detail))
        return events
