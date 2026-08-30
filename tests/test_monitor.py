import json
import threading
from pathlib import Path

from nanny.feishu import FeishuClient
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


def test_thread_start_failure_never_propagates(tmp_path, monkeypatch):
    class BoomThread:  # 模拟线程资源耗尽:Thread 构造即抛 RuntimeError
        def __init__(self, *args, **kwargs):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr("nanny.monitor.threading.Thread", BoomThread)
    m = Monitor(FakeNotifier(), log_dir=tmp_path)
    m.document_ingested("a.pdf", 1, 1)  # 分发失败不应抛异常
    log = (tmp_path / "nanny.log").read_text(encoding="utf-8")
    assert "document_ingested" in log  # 本地日志仍写入
    assert "飞书推送分发异常" in log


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


def test_monitor_with_real_feishu_client(tmp_path, monkeypatch):
    # 真 FeishuClient 集成:防止将来 send 改参数名而 FakeNotifier 测试全绿、生产 keyword 调用断链
    class FakeResp:
        def read(self) -> bytes:
            return json.dumps({"code": 0}).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    captured = {}
    done = threading.Event()

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        done.set()
        return FakeResp()

    monkeypatch.setattr("nanny.feishu.urllib.request.urlopen", fake_urlopen)
    m = Monitor(FeishuClient("https://open.feishu.cn/open-apis/bot/v2/hook/t"), log_dir=tmp_path)
    m.document_ingested("real.pdf", 5, 200)
    assert done.wait(2), "应当异步发送飞书"
    body = json.loads(captured["req"].data.decode("utf-8"))
    assert body["msg_type"] == "interactive"
    assert body["card"]["header"]["template"] == "blue"  # info 级别 → 蓝色 header
    divs = [e["text"]["content"] for e in body["card"]["elements"] if e["tag"] == "div"]
    assert any("real.pdf" in d for d in divs)
    notes = [e for e in body["card"]["elements"] if e["tag"] == "note"]
    assert notes and "主机: " in notes[0]["elements"][0]["content"]
    log = (tmp_path / "nanny.log").read_text(encoding="utf-8")
    assert "document_ingested" in log and "real.pdf" in log
