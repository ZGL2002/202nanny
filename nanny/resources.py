import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import psutil

from .config import Settings
from .monitor import Monitor

try:  # GPU 监控可选:未安装 pynvml 或无 N 卡时静默降级
    import pynvml

    pynvml.nvmlInit()
    _NVML_OK = True
except Exception:
    _NVML_OK = False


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


class _Sampler:
    """采集一轮指标 → {key: MetricSample}(含未超限项,恢复通知依赖它)。
    首轮只建立基线(CPU 区间与网络差分都需要前值),返回空。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        Path(settings.data_dir).mkdir(parents=True, exist_ok=True)  # 磁盘检查需要路径存在
        self._primed = False
        self._net_last: tuple[int, int, float] | None = None

    def gpu_enabled(self) -> bool:
        return _NVML_OK

    def sample(self) -> dict[str, MetricSample]:
        if not self._primed:
            psutil.cpu_percent(interval=None)  # 丢弃首次区间无意义值,建立基线
            c = psutil.net_io_counters()
            self._net_last = (c.bytes_sent, c.bytes_recv, time.monotonic())
            self._primed = True
            return {}

        out: dict[str, MetricSample] = {}
        t = self.settings
        cpu = psutil.cpu_percent(interval=None)
        out["cpu"] = MetricSample(
            "cpu", f"CPU {cpu:.0f}%(阈值 {t.cpu_alert_percent}%)", cpu >= t.cpu_alert_percent
        )
        for path in self._disk_paths():
            usage = shutil.disk_usage(path)
            free_pct = usage.free / usage.total * 100
            out[f"disk:{path}"] = MetricSample(
                f"disk:{path}",
                f"{path} 剩余 {free_pct:.1f}%(阈值 {t.disk_alert_percent}%)",
                free_pct < t.disk_alert_percent,
            )
        c = psutil.net_io_counters()
        now = time.monotonic()
        s0, r0, t0 = self._net_last or (c.bytes_sent, c.bytes_recv, now)
        mbps = (c.bytes_sent - s0 + c.bytes_recv - r0) / max(1e-6, now - t0) / 1024 / 1024
        self._net_last = (c.bytes_sent, c.bytes_recv, now)
        out["net"] = MetricSample(
            "net",
            f"网络流量 {mbps:.0f} MB/s(阈值 {t.net_alert_mbps} MB/s)",
            mbps >= t.net_alert_mbps,
        )
        out.update(self._gpu_samples())
        return out

    def _disk_paths(self) -> list[str]:
        """根盘与数据盘都查;同一分区(st_dev 相同)只报一次。"""
        paths = ["/", str(Path(self.settings.data_dir).resolve())]
        uniq: list[str] = []
        seen_devs: set[int] = set()
        for p in paths:
            dev = os.stat(p).st_dev
            if dev not in seen_devs:
                seen_devs.add(dev)
                uniq.append(p)
        return uniq

    def _gpu_samples(self) -> dict[str, MetricSample]:
        if not _NVML_OK:
            return {}
        try:
            out = {}
            for i in range(pynvml.nvmlDeviceGetCount()):
                util = pynvml.nvmlDeviceGetUtilizationRates(pynvml.nvmlDeviceGetHandleByIndex(i)).gpu
                out[f"gpu:{i}"] = MetricSample(
                    f"gpu:{i}",
                    f"GPU{i} 利用率 {util}%(阈值 {self.settings.gpu_alert_percent}%)",
                    util >= self.settings.gpu_alert_percent,
                )
            return out
        except Exception:
            return {}  # 驱动瞬时不可用等,本轮跳过 GPU


class ResourceMonitor:
    """守护巡检线程:采样 → AlertEngine → 事件转发 Monitor;单轮异常吞掉只记本地。"""

    def __init__(
        self,
        settings: Settings,
        monitor: Monitor,
        sample_fn: Callable[[], dict[str, MetricSample]] | None = None,
    ):
        self._interval = max(1, settings.monitor_interval_seconds)
        self._monitor = monitor
        self._sampler = _Sampler(settings)
        self._engine = AlertEngine(settings.monitor_confirm_ticks, settings.resource_realert_minutes)
        self._sample = sample_fn or self._sampler.sample

    def run_once(self) -> None:
        try:
            events = self._engine.feed(self._sample())
        except Exception as e:  # 采样失败不致命:记本地,下一轮继续
            self._monitor.note(f"资源巡检异常(已跳过本轮):{e}")
            return
        for ev in events:
            if ev.kind == "alert":
                self._monitor.resource_alert(ev.key, ev.detail)
            else:
                self._monitor.resource_recovered(ev.key, ev.detail)

    def start(self) -> None:
        if not self._sampler.gpu_enabled():
            self._monitor.note("GPU 监控未启用(未安装 pynvml 或无 N 卡),仅巡检 CPU/磁盘/流量")

        def loop() -> None:
            while True:
                try:
                    self.run_once()
                except Exception as e:  # run_once 只防护采样;monitor 回调异常不得让线程退出
                    self._monitor.note(f"资源巡检线程异常(已跳过本轮):{e}")
                time.sleep(self._interval)

        threading.Thread(target=loop, daemon=True, name="nanny-resource-monitor").start()
