import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .feishu import FeishuClient


class Monitor:
    """事件门面:每个事件 = 本地一行日志 + 可选飞书卡片(后台线程发送)。
    所有公开方法吞掉通知链路自身异常,绝不影响业务流程。"""

    def __init__(self, notifier: FeishuClient | None, log_dir: str | Path = "./logs"):
        self._notifier = notifier
        log_path = Path(log_dir) / "nanny.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # getLogger 是进程级单例:重复构造(如测试用不同目录)时清掉旧 handler,以最后一次为准
        self._log = logging.getLogger("nanny")
        self._log.setLevel(logging.INFO)
        self._log.propagate = False  # 不向 root 传播,避免 Gradio 接管 root 后重复输出
        for h in list(self._log.handlers):
            self._log.removeHandler(h)
        handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        self._log.addHandler(handler)

    # ---- 业务事件 ----

    def document_ingested(self, source: str, n_chunks: int, n_chars: int) -> None:
        self._emit(
            "info",
            f"📥 文档入库:{source}",
            f"document_ingested source={source} chunks={n_chunks} chars={n_chars}",
            [f"文件:{source}", f"切分:{n_chunks} 块 / {n_chars} 字"],
        )

    def document_ingest_failed(self, source: str, error: str) -> None:
        self._emit(
            "error",
            f"❌ 入库失败:{source}",
            f"document_ingest_failed source={source} error={error}",
            [f"文件:{source}", f"原因:{error}"],
            log_level=logging.ERROR,
        )

    def document_deleted(self, source: str) -> None:
        self._emit(
            "info",
            f"🗑️ 文档删除:{source}",
            f"document_deleted source={source}",
            [f"文件:{source}"],
        )

    def api_failed(self, where: str, model: str, error: str) -> None:
        self._emit(
            "error",
            f"⚠️ API 调用失败({where})",
            f"api_failed where={where} model={model} error={error}",
            [f"环节:{where}(模型 {model})", f"原因:{error}"],
            log_level=logging.ERROR,
        )

    def service_started(self, llm_model: str = "", feishu_on: bool = True) -> None:
        self._emit(
            "info",
            "🟢 服务启动",
            "service_started",
            [
                f"LLM 模型:{llm_model or '(未配置)'}",
                f"飞书通知:{'已启用' if feishu_on else '未启用(仅本地日志)'}",
            ],
        )

    def service_stopped(self) -> None:
        # 退出路径(atexit)没有下一轮了:同步发送,超时收紧到 3s
        self._emit("info", "⏹️ 服务已停止", "service_stopped", ["服务进程已退出"], sync=True)

    # ---- 资源事件(由 resources.ResourceMonitor 调用)----

    def resource_alert(self, kind: str, detail: str) -> None:
        self._emit(
            "warning",
            f"🚨 资源异常:{kind}",
            f"resource_alert key={kind} detail={detail}",
            [f"指标:{kind}", f"状态:{detail}"],
            log_level=logging.WARNING,
        )

    def resource_recovered(self, kind: str, detail: str) -> None:
        self._emit(
            "recovery",
            f"✅ 资源恢复:{kind}",
            f"resource_recovered key={kind} detail={detail}",
            [f"指标:{kind}", f"状态:{detail}"],
        )

    def note(self, message: str) -> None:
        """仅记本地日志(巡检线程说明、跳过原因等,不值得打扰群)。"""
        self._log.info("%s", message)

    # ---- 内部 ----

    def _emit(
        self,
        level: str,
        title: str,
        log_line: str,
        lines: list[str],
        log_level: int = logging.INFO,
        sync: bool = False,
    ) -> None:
        self._log.log(log_level, "%s", log_line)
        if self._notifier is None:
            return
        if sync:
            self._safe_send(level, title, lines, sync=True)
        else:
            try:
                threading.Thread(
                    target=self._safe_send, args=(level, title, lines, sync), daemon=True
                ).start()
            except Exception as e:  # 线程资源耗尽等分发失败:只记本地,事件方法不抛异常
                self._log.warning("飞书推送分发异常(已跳过):%s %s", title, e)

    def _safe_send(self, level: str, title: str, lines: list[str], sync: bool = False) -> None:
        try:
            # 同步路径(退出时发停止通知)把超时收紧到 3s,异步路径用客户端默认超时
            ok = self._notifier.send(level, title, lines, timeout=3.0 if sync else None)
        except Exception as e:  # 通知链路自身异常只记本地
            self._log.warning("飞书推送异常(已跳过):%s %s", title, e)
            return
        if not ok:
            self._log.warning("飞书推送失败(已跳过):%s", title)
