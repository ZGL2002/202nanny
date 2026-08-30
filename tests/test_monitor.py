import threading
from pathlib import Path

from nanny.monitor import Monitor


class FakeNotifier:
    """mode: ok = 正常发送;false = 返回 False;raise = 抛异常"""

    def __init__(self, mode: str = "ok"):
        self.mode = mode
        self.sent = []
        self.done = threading.Event()

    def send(self, level, title, lines, timeout=None):
        if self.mode == "raise":
            self.done.set()
            raise RuntimeError("network down")
        if self.mode == "ok":
            self.sent.append((level, title, list(lines), timeout))
        self.done.set()
        return self.mode == "ok"


def test_event_logs_to_file_and_dispatches_feishu(tmp_path):
    notifier = FakeNotifier()
    m = Monitor(notifier, log_dir=tmp_path)
    m.document_ingested("sample.pdf", 10, 5000)
    assert notifier.done.wait(2), "应当异步发送飞书"
    level, title, lines, _ = notifier.sent[0]
    assert level == "info"
    assert "📥" in title and "sample.pdf" in title
    assert any("10 块" in ln for ln in lines)
    log = (tmp_path / "nanny.log").read_text(encoding="utf-8")
    assert "document_ingested" in log and "sample.pdf" in log


def test_without_notifier_only_local_log(tmp_path):
    m = Monitor(None, log_dir=tmp_path)
    m.document_deleted("old.pdf")
    m.api_failed("chat", "glm-4-flash", "超时")
    log = (tmp_path / "nanny.log").read_text(encoding="utf-8")
    assert "document_deleted" in log
    assert "api_failed" in log and "ERROR" in log


def test_notifier_returning_false_or_raising_never_propagates(tmp_path):
    for mode in ("false", "raise"):
        notifier = FakeNotifier(mode)
        m = Monitor(notifier, log_dir=tmp_path)
        m.document_ingested("a.pdf", 1, 1)  # 不应抛异常
        m.resource_alert("cpu", "CPU 96%")
        assert notifier.done.wait(2)  # 等发送线程跑完再断言日志
    log = (tmp_path / "nanny.log").read_text(encoding="utf-8")
    assert "飞书推送" in log  # 失败被记为本地 WARNING


def test_service_stopped_sends_synchronously(tmp_path):
    notifier = FakeNotifier()
    m = Monitor(notifier, log_dir=tmp_path)
    m.service_stopped()
    assert notifier.sent, "同步发送,无需等待线程"
    assert "停止" in notifier.sent[0][1]


def test_service_started_lines(tmp_path):
    notifier = FakeNotifier()
    m = Monitor(notifier, log_dir=tmp_path)
    m.service_started(llm_model="glm-4-flash", feishu_on=True)
    assert notifier.done.wait(2)
    _, title, lines, _ = notifier.sent[0]
    assert "🟢" in title
    assert any("glm-4-flash" in ln for ln in lines)
