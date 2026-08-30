# 日志监控 + 飞书通知 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重要事件(文档入库/删除、LLM/Embedding API 最终失败、服务启停、CPU/GPU/磁盘/流量异常)落地本地轮转日志并自动推送飞书群机器人卡片。

**Architecture:** 三个新模块与 RAG 并列:`feishu.py`(Webhook 客户端)、`monitor.py`(事件门面:本地日志 + 分发飞书)、`resources.py`(采样 + 阈值状态机 + 守护巡检线程)。业务模块以可选构造参数 `monitor=None` 注入埋点,不传即无感知。

**Tech Stack:** Python 3.11(conda 环境 `nanny`)、标准库 logging/urllib/threading、psutil(新依赖)、pynvml(可选,未装自动降级)。

**Spec:** `docs/superpowers/specs/2026-08-30-monitoring-feishu-design.md`

## Global Constraints

- Python 3.11,统一 conda 环境 `nanny`;测试命令:`conda run -n nanny python -m pytest -v`,全部离线(不打真实 API、不发真实飞书请求);
- 面向用户的文案(卡片内容、日志中文描述)一律中文;
- 新增依赖仅 `psutil`;`pynvml` 只作为注释可选,不进默认依赖;
- 通知链路任何异常不上抛、不重试、不阻塞业务(发送在 daemon 线程,唯一例外 `service_stopped` 同步发送);
- 既有测试与既有行为不得改动:新构造参数必须带默认值,既有测试文件只增不改断言;
- 提交信息风格沿用仓库惯例:`feat:/docs: + 中文描述`;
- Monitor 事件方法内部吞掉一切异常(只记本地 WARNING),这是各埋点 `if self._monitor:` 后裸调的安全前提。

---

### Task 1: Settings 新配置项 + .env.example

**Files:**
- Modify: `nanny/config.py`(dataclass 字段区 10-24 行、load 赋值区 45-59 行)
- Modify: `.env.example`(文件末尾追加)
- Test: `tests/test_config.py`(文件末尾追加两个测试)

**Interfaces:**
- Consumes: 现有 `Settings` / `get` / `get_int` 机制(不变)。
- Produces: `Settings` 新字段(后续任务按名使用):`feishu_webhook_url: str = ""`、`feishu_secret: str = ""`、`log_dir: str = "./logs"`、`monitor_interval_seconds: int = 60`、`cpu_alert_percent: int = 90`、`gpu_alert_percent: int = 95`、`disk_alert_percent: int = 10`、`net_alert_mbps: int = 100`、`monitor_confirm_ticks: int = 3`、`resource_realert_minutes: int = 30`。

- [ ] **Step 1: Write the failing test**

在 `tests/test_config.py` 末尾追加:

```python
def test_monitor_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.feishu_webhook_url == ""
    assert s.feishu_secret == ""
    assert s.log_dir == "./logs"
    assert s.monitor_interval_seconds == 60
    assert s.cpu_alert_percent == 90
    assert s.gpu_alert_percent == 95
    assert s.disk_alert_percent == 10
    assert s.net_alert_mbps == 100
    assert s.monitor_confirm_ticks == 3
    assert s.resource_realert_minutes == 30


def test_monitor_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    for k, v in {
        "FEISHU_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/t",
        "FEISHU_SECRET": "sec",
        "LOG_DIR": "./mylogs",
        "MONITOR_INTERVAL_SECONDS": "30",
        "CPU_ALERT_PERCENT": "80",
        "DISK_ALERT_PERCENT": "20",
        "NET_ALERT_MBPS": "50",
        "MONITOR_CONFIRM_TICKS": "5",
        "RESOURCE_REALERT_MINUTES": "15",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.feishu_webhook_url.endswith("hook/t")
    assert s.feishu_secret == "sec"
    assert s.log_dir == "./mylogs"
    assert s.monitor_interval_seconds == 30
    assert s.cpu_alert_percent == 80
    assert s.disk_alert_percent == 20
    assert s.net_alert_mbps == 50
    assert s.monitor_confirm_ticks == 5
    assert s.resource_realert_minutes == 15
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_config.py -v`
Expected: FAIL,`AttributeError: ... no attribute 'feishu_webhook_url'` 之类。

- [ ] **Step 3: Write minimal implementation**

`nanny/config.py` dataclass 字段区(`app_password` 之后)追加:

```python
    feishu_webhook_url: str = ""
    feishu_secret: str = ""
    log_dir: str = "./logs"
    monitor_interval_seconds: int = 60
    cpu_alert_percent: int = 90
    gpu_alert_percent: int = 95
    disk_alert_percent: int = 10
    net_alert_mbps: int = 100
    monitor_confirm_ticks: int = 3
    resource_realert_minutes: int = 30
```

`load()` 赋值区(`s.app_password = ...` 之后、`missing` 检查之前)追加:

```python
        s.feishu_webhook_url = get("FEISHU_WEBHOOK_URL", s.feishu_webhook_url)
        s.feishu_secret = get("FEISHU_SECRET", s.feishu_secret)
        s.log_dir = get("LOG_DIR", s.log_dir)
        s.monitor_interval_seconds = get_int("MONITOR_INTERVAL_SECONDS", s.monitor_interval_seconds)
        s.cpu_alert_percent = get_int("CPU_ALERT_PERCENT", s.cpu_alert_percent)
        s.gpu_alert_percent = get_int("GPU_ALERT_PERCENT", s.gpu_alert_percent)
        s.disk_alert_percent = get_int("DISK_ALERT_PERCENT", s.disk_alert_percent)
        s.net_alert_mbps = get_int("NET_ALERT_MBPS", s.net_alert_mbps)
        s.monitor_confirm_ticks = get_int("MONITOR_CONFIRM_TICKS", s.monitor_confirm_ticks)
        s.resource_realert_minutes = get_int("RESOURCE_REALERT_MINUTES", s.resource_realert_minutes)
```

`.env.example` 末尾追加:

```

# 日志监控与飞书通知(可选;FEISHU_WEBHOOK_URL 不填 = 只记本地日志、不推送)
FEISHU_WEBHOOK_URL=
# 机器人开启「签名校验」时才需要填
FEISHU_SECRET=
LOG_DIR=./logs
MONITOR_INTERVAL_SECONDS=60
CPU_ALERT_PERCENT=90
GPU_ALERT_PERCENT=95
DISK_ALERT_PERCENT=10
NET_ALERT_MBPS=100
MONITOR_CONFIRM_TICKS=3
RESOURCE_REALERT_MINUTES=30
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_config.py -v`
Expected: 全部 PASS(含既有测试)。

- [ ] **Step 5: Commit**

```bash
git add nanny/config.py .env.example tests/test_config.py
git commit -m "feat: 监控与飞书通知配置项"
```

---

### Task 2: FeishuClient(飞书 Webhook 客户端)

**Files:**
- Create: `nanny/feishu.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: 无(纯标准库)。
- Produces: `FeishuClient(webhook_url: str, secret: str = "", timeout: float = 5.0)`;`send(level: str, title: str, lines: list[str], timeout: float | None = None) -> bool`。level ∈ {"info","error","warning","recovery"} → 颜色 blue/red/orange/green。Task 3 的 Monitor 依赖此签名。

- [ ] **Step 1: Write the failing test**

创建 `tests/test_feishu.py`:

```python
import base64
import hashlib
import hmac
import json
import urllib.error

from nanny.feishu import FeishuClient

URL = "https://open.feishu.cn/open-apis/bot/v2/hook/test"


class FakeResp:
    def __init__(self, body: dict):
        self._body = body

    def read(self) -> bytes:
        return json.dumps(self._body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _capture_urlopen(monkeypatch, body: dict):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return FakeResp(body)

    monkeypatch.setattr("nanny.feishu.urllib.request.urlopen", fake_urlopen)
    return captured


def test_card_structure_and_success(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    ok = FeishuClient(URL).send("error", "❌ 入库失败", ["文件: a.pdf", "原因: 解析失败"])
    assert ok is True
    body = json.loads(captured["req"].data.decode("utf-8"))
    assert body["msg_type"] == "interactive"
    assert body["card"]["header"]["template"] == "red"
    assert body["card"]["header"]["title"]["content"] == "❌ 入库失败"
    divs = [e["text"]["content"] for e in body["card"]["elements"] if e["tag"] == "div"]
    assert divs == ["文件: a.pdf", "原因: 解析失败"]
    notes = [e for e in body["card"]["elements"] if e["tag"] == "note"]
    assert notes and "主机: " in notes[0]["elements"][0]["content"]  # 脚注带主机名


def test_level_color_mapping(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    client = FeishuClient(URL)
    for level, color in [
        ("info", "blue"),
        ("error", "red"),
        ("warning", "orange"),
        ("recovery", "green"),
        ("未知级别", "blue"),  # 未知按 info 处理
    ]:
        assert client.send(level, "标题", ["内容"]) is True
        body = json.loads(captured["req"].data.decode("utf-8"))
        assert body["card"]["header"]["template"] == color


def test_sign_payload_when_secret_set(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    assert FeishuClient(URL, secret="mysecret").send("info", "标题", ["内容"]) is True
    body = json.loads(captured["req"].data.decode("utf-8"))
    ts = body["timestamp"]
    # 飞书加签规则:以 "{timestamp}\n{secret}" 为 key 的 HMAC-SHA256 再 base64
    expected = base64.b64encode(
        hmac.new(f"{ts}\nmysecret".encode("utf-8"), digestmod=hashlib.sha256).digest()
    ).decode("utf-8")
    assert body["sign"] == expected


def test_no_sign_without_secret(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    FeishuClient(URL).send("info", "标题", ["内容"])
    body = json.loads(captured["req"].data.decode("utf-8"))
    assert "sign" not in body and "timestamp" not in body


def test_http_error_returns_false(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr("nanny.feishu.urllib.request.urlopen", fake_urlopen)
    assert FeishuClient(URL).send("info", "标题", ["内容"]) is False


def test_nonzero_code_returns_false(monkeypatch):
    _capture_urlopen(monkeypatch, {"code": 9499, "msg": "sign match fail or timestamp expired"})
    assert FeishuClient(URL, secret="s").send("info", "标题", ["内容"]) is False


def test_timeout_override_used(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    FeishuClient(URL, timeout=5.0).send("info", "标题", ["内容"], timeout=3.0)
    assert captured["timeout"] == 3.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_feishu.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.feishu'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/feishu.py`:

```python
import base64
import hashlib
import hmac
import json
import socket
import time
import urllib.request

# 级别 → 交互卡片 header 颜色模板;未知级别按 info(蓝)处理
_COLORS = {"info": "blue", "error": "red", "warning": "orange", "recovery": "green"}


class FeishuClient:
    """飞书群自定义机器人 Webhook 客户端。发送失败只返回 False:不抛异常、不重试。"""

    def __init__(self, webhook_url: str, secret: str = "", timeout: float = 5.0):
        self.webhook_url = webhook_url
        self.secret = secret
        self.timeout = timeout

    def send(self, level: str, title: str, lines: list[str], timeout: float | None = None) -> bool:
        req = urllib.request.Request(
            self.webhook_url,
            data=json.dumps(self._payload(level, title, lines)).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout if timeout is not None else self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return body.get("code", 0) == 0
        except Exception:
            return False

    def _payload(self, level: str, title: str, lines: list[str]) -> dict:
        card: dict = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": _COLORS.get(level, "blue"),
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": line}} for line in lines
                ]
                + [
                    {
                        "tag": "note",
                        "elements": [
                            {
                                "tag": "plain_text",
                                "content": f"{time.strftime('%Y-%m-%d %H:%M:%S')} | 主机: {socket.gethostname()}",
                            }
                        ],
                    }
                ],
            },
        }
        if self.secret:
            timestamp = str(int(time.time()))
            # 飞书自定义机器人加签:以 "{timestamp}\n{secret}" 为 key 的 HMAC-SHA256,再 base64
            string_to_sign = f"{timestamp}\n{self.secret}"
            sign = base64.b64encode(
                hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
            ).decode("utf-8")
            card["timestamp"] = timestamp
            card["sign"] = sign
        return card
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_feishu.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/feishu.py tests/test_feishu.py
git commit -m "feat: 飞书 Webhook 客户端(卡片/加签/失败返回 False)"
```

---

### Task 3: Monitor 事件门面 + 本地轮转日志

**Files:**
- Create: `nanny/monitor.py`
- Test: `tests/test_monitor.py`

**Interfaces:**
- Consumes: `FeishuClient.send(level, title, lines, timeout=None) -> bool`(Task 2)。
- Produces: `Monitor(notifier: FeishuClient | None, log_dir: str | Path = "./logs")`,事件方法(签名固定,Task 5/6/7 按此调用):
  - `document_ingested(source: str, n_chunks: int, n_chars: int)`
  - `document_ingest_failed(source: str, error: str)`
  - `document_deleted(source: str)`
  - `api_failed(where: str, model: str, error: str)`
  - `service_started(llm_model: str = "", feishu_on: bool = True)`
  - `service_stopped()`(同步发送)
  - `resource_alert(kind: str, detail: str)`
  - `resource_recovered(kind: str, detail: str)`
  - `note(message: str)`(仅本地日志,不推飞书)

- [ ] **Step 1: Write the failing test**

创建 `tests/test_monitor.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_monitor.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.monitor'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/monitor.py`:

```python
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
            threading.Thread(
                target=self._safe_send, args=(level, title, lines, sync), daemon=True
            ).start()

    def _safe_send(self, level: str, title: str, lines: list[str], sync: bool = False) -> None:
        try:
            # 同步路径(退出时发停止通知)把超时收紧到 3s,异步路径用客户端默认超时
            ok = self._notifier.send(level, title, lines, timeout=3.0 if sync else None)
        except Exception as e:  # 通知链路自身异常只记本地
            self._log.warning("飞书推送异常(已跳过):%s %s", title, e)
            return
        if not ok:
            self._log.warning("飞书推送失败(已跳过):%s", title)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_monitor.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/monitor.py tests/test_monitor.py
git commit -m "feat: Monitor 事件门面与本地轮转日志"
```

---

### Task 4: AlertEngine 阈值状态机(纯逻辑)

**Files:**
- Create: `nanny/resources.py`(本任务只写纯逻辑部分,Task 5 再扩展采样与线程)
- Test: `tests/test_resources.py`

**Interfaces:**
- Consumes: 无。
- Produces(Task 5 依赖):
  - `MetricSample(key: str, detail: str, violated: bool)`(dataclass)
  - `AlertEvent(kind: str, key: str, detail: str)`(dataclass;kind ∈ {"alert","recover"})
  - `AlertEngine(confirm_ticks: int = 3, realert_minutes: int = 30, clock: Callable[[], float] = time.monotonic)`,`feed(samples: dict[str, MetricSample]) -> list[AlertEvent]`

- [ ] **Step 1: Write the failing test**

创建 `tests/test_resources.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_resources.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.resources'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/resources.py`:

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_resources.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/resources.py tests/test_resources.py
git commit -m "feat: 资源告警状态机 AlertEngine"
```

---

### Task 5: 资源采样器 + ResourceMonitor 巡检线程(psutil)

**Files:**
- Modify: `nanny/resources.py`(文件末尾追加采样器与线程)
- Modify: `requirements.txt`(追加 psutil,注释 pynvml)
- Test: `tests/test_resources.py`(末尾追加)

**Interfaces:**
- Consumes: `Settings` 新配置字段(Task 1)、`Monitor.resource_alert / resource_recovered / note`(Task 3)、`MetricSample / AlertEngine`(Task 4)。
- Produces: `ResourceMonitor(settings: Settings, monitor: Monitor, sample_fn: Callable[[], dict[str, MetricSample]] | None = None)`;`run_once() -> None`;`start() -> None`(daemon 线程)。Task 7 调用 `ResourceMonitor(s, monitor).start()`。

- [ ] **Step 1: Install psutil**

```bash
conda run -n nanny pip install "psutil>=5.9"
```

`requirements.txt` 末尾追加:

```
psutil>=5.9
# 可选:GPU 利用率监控(不装则自动跳过 GPU 指标)
# pynvml>=11
```

- [ ] **Step 2: Write the failing test**

`tests/test_resources.py` 末尾追加(导入区补 `from nanny.config import Settings`、`from nanny.resources import ResourceMonitor`):

```python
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
```

- [ ] **Step 3: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_resources.py -v`
Expected: 新增测试 FAIL,`ImportError: cannot import name 'ResourceMonitor'`。

- [ ] **Step 4: Write minimal implementation**

`nanny/resources.py` 顶部导入区改为:

```python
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
```

文件末尾追加:

```python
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
                self.run_once()
                time.sleep(self._interval)

        threading.Thread(target=loop, daemon=True, name="nanny-resource-monitor").start()
```

- [ ] **Step 5: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_resources.py -v`
Expected: 全部 PASS(含 Task 4 的状态机测试)。

- [ ] **Step 6: Commit**

```bash
git add nanny/resources.py tests/test_resources.py requirements.txt
git commit -m "feat: psutil/GPU 资源采样与后台巡检线程"
```

---

### Task 6: 业务埋点(rag / llm / embeddings 构造注入)

**Files:**
- Modify: `nanny/rag.py`(imports、`__init__`、`ingest`、`delete`)
- Modify: `nanny/llm.py`(imports、`__init__`、`chat` 两个 raise 分支)
- Modify: `nanny/embeddings.py`(imports、`__init__`、`_embed_batch` 两个 raise 分支)
- Test: `tests/test_rag.py`、`tests/test_llm.py`、`tests/test_embeddings.py`(各追加)

**Interfaces:**
- Consumes: `Monitor` 全部事件方法(Task 3)。
- Produces: `RagPipeline(settings, chat, embeddings, db, monitor: Monitor | None = None)`;`ChatClient(base_url, api_key, model, timeout=60.0, max_retries=3, client=None, monitor: Monitor | None = None)`;`EmbeddingClient(base_url, api_key, model, batch_size=10, max_retries=3, timeout=60.0, client=None, monitor: Monitor | None = None)`。Task 7 按这些签名注入。

- [ ] **Step 1: Write the failing tests**

`tests/test_rag.py`:导入区补 `from nanny.errors import NannyError`;`_pipeline` 改为:

```python
def _pipeline(tmp_path, monitor=None):
    settings = Settings(data_dir=str(tmp_path / "data"))
    db = VectorDB(path=str(tmp_path / "chroma"), dim=DIM)
    chat = FakeChat()
    emb = FakeEmbeddings()
    return RagPipeline(settings, chat, emb, db, monitor=monitor), chat, emb, db
```

文件末尾追加:

```python
class FakeMonitor:
    def __init__(self):
        self.ingested = []
        self.ingest_failed = []
        self.deleted = []

    def document_ingested(self, source, n_chunks, n_chars):
        self.ingested.append((source, n_chunks, n_chars))

    def document_ingest_failed(self, source, error):
        self.ingest_failed.append((source, error))

    def document_deleted(self, source):
        self.deleted.append(source)


def test_ingest_notifies_monitor(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    report = pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    assert m.ingested == [(report.source, report.n_chunks, report.n_chars)]
    assert m.ingest_failed == []


def test_ingest_failure_notifies_and_reraises(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"not a pdf")
    try:
        pipe.ingest(bad)
        assert False, "应当抛出解析异常"
    except Exception:
        pass
    assert m.ingest_failed and m.ingest_failed[0][0] == "broken.pdf"
    assert m.ingested == []


def test_delete_notifies_monitor(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    assert pipe.delete("sample.pdf") is True
    assert m.deleted == ["sample.pdf"]
```

`tests/test_llm.py` 末尾追加:

```python
class FakeMonitor:
    def __init__(self):
        self.api_failures = []

    def api_failed(self, where, model, error):
        self.api_failures.append((where, model, error))


def test_retry_exhausted_notifies_monitor(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, _ = _fake_client(fail_times=99)
    m = FakeMonitor()
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client, monitor=m)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert len(m.api_failures) == 1
    where, model, error = m.api_failures[0]
    assert where == "chat" and model == "glm-4-flash" and error


def test_non_retryable_notifies_monitor():
    def create(model, messages, **kw):
        raise RuntimeError("network down")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    m = FakeMonitor()
    c = ChatClient(base_url="http://x", api_key="k", model="m2", client=client, monitor=m)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert m.api_failures and m.api_failures[0][:2] == ("chat", "m2")
```

`tests/test_embeddings.py` 末尾追加:

```python
class FakeMonitor:
    def __init__(self):
        self.api_failures = []

    def api_failed(self, where, model, error):
        self.api_failures.append((where, model, error))


def test_retry_exhausted_notifies_monitor(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, _ = _client(fail_times=99)
    m = FakeMonitor()
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", client=client, monitor=m)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert len(m.api_failures) == 1
    assert m.api_failures[0][:2] == ("embedding", "m")


def test_non_retryable_notifies_monitor():
    calls = []

    def create(model, input):
        calls.append(list(input))
        raise AuthenticationError(
            message="401 无效 Key",
            response=httpx.Response(401, request=httpx.Request("POST", "http://t")),
            body=None,
        )

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    m = FakeMonitor()
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", client=client, monitor=m)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert m.api_failures and m.api_failures[0][:2] == ("embedding", "m")
    assert len(calls) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `conda run -n nanny python -m pytest tests/test_rag.py tests/test_llm.py tests/test_embeddings.py -v`
Expected: 新增测试 FAIL(`TypeError: unexpected keyword 'monitor'` 或断言失败),既有测试 PASS。

- [ ] **Step 3: Write minimal implementation**

`nanny/rag.py`:

导入区加 `from .monitor import Monitor`。`__init__` 参数列表末尾加 `monitor: Monitor | None = None`,体内 `self.db = db` 之后加 `self._monitor = monitor`。

`ingest` 整体替换为:

```python
    def ingest(self, path: str | Path) -> IngestReport:
        p = Path(path)
        try:
            doc = parse(p, chunk_size=self.settings.chunk_size)
            uploads = Path(self.settings.data_dir) / "uploads"  # 原稿存档,便于换库重建
            uploads.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, uploads / p.name)
            chunks = chunk_segments(doc.segments, self.settings.chunk_size, self.settings.chunk_overlap)
            vectors = self.embeddings.embed_texts([c.text for c in chunks])
            updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.db.replace(doc.source, chunks, vectors, updated_at=updated_at)
            self._gen += 1
            report = IngestReport(
                source=doc.source, n_chunks=len(chunks), n_chars=sum(len(c.text) for c in chunks)
            )
        except Exception as e:
            if self._monitor:
                self._monitor.document_ingest_failed(p.name, str(e))
            raise
        if self._monitor:
            self._monitor.document_ingested(report.source, report.n_chunks, report.n_chars)
        return report
```

`delete` 替换为:

```python
    def delete(self, source: str) -> bool:
        """删除文档并失效答案缓存(UI 删除入口,勿绕过直接调 db)。"""
        ok = self.db.delete_by_source(source)
        if ok:
            self._gen += 1
            if self._monitor:
                self._monitor.document_deleted(source)
        return ok
```

`nanny/llm.py`:

导入区加 `from .monitor import Monitor`。`__init__` 参数末尾加 `monitor: Monitor | None = None`,体内加 `self._monitor = monitor`。`chat` 中两个失败分支改为(重试耗尽分支):

```python
            except _RETRYABLE as e:
                if attempt == retries - 1:
                    if self._monitor:
                        self._monitor.api_failed("chat", self.model, str(e))
                    raise NannyError(
                        f"调用 LLM 失败({self.model}):请检查网络、API Key 与配额。{e}"
                    ) from e
                time.sleep(2**attempt)
            except Exception as e:
                if self._monitor:
                    self._monitor.api_failed("chat", self.model, str(e))
                raise NannyError(f"调用 LLM 失败({self.model}):请检查网络与 API Key。{e}") from e
```

`nanny/embeddings.py` 同样:导入 `Monitor`,`__init__` 加 `monitor: Monitor | None = None` 与 `self._monitor = monitor`,`_embed_batch` 两个 raise 分支前各加:

```python
                if self._monitor:
                    self._monitor.api_failed("embedding", self.model, str(e))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `conda run -n nanny python -m pytest tests/test_rag.py tests/test_llm.py tests/test_embeddings.py -v`
Expected: 全部 PASS(新增 + 既有)。

- [ ] **Step 5: Commit**

```bash
git add nanny/rag.py nanny/llm.py nanny/embeddings.py tests/test_rag.py tests/test_llm.py tests/test_embeddings.py
git commit -m "feat: 入库/删除/API 失败事件埋点"
```

---

### Task 7: main.py 组装 + README + 全量验证

**Files:**
- Modify: `main.py`(整体替换 `main()` 主体)
- Modify: `README.md`(功能列表 + 新章节)
- Test: 无新测试(main 不可离线单测);验证 = 全量回归 + 手工验收清单

**Interfaces:**
- Consumes: `FeishuClient`(Task 2)、`Monitor`(Task 3)、`ResourceMonitor`(Task 5)、Task 6 的注入参数。
- Produces: 完整可运行的服务,满足规格第 1 节成功标准。

- [ ] **Step 1: Modify main.py**

整体替换为:

```python
import atexit
from pathlib import Path

from nanny.config import Settings
from nanny.embeddings import EmbeddingClient
from nanny.errors import NannyError
from nanny.feishu import FeishuClient
from nanny.llm import ChatClient
from nanny.monitor import Monitor
from nanny.rag import RagPipeline
from nanny.resources import ResourceMonitor
from nanny.ui import build_app
from nanny.vectordb import VectorDB


def main():
    try:
        s = Settings.load()
    except NannyError as e:
        raise SystemExit(f"配置错误:{e}\n请参考 .env.example 创建 .env 并填入 API Key。")
    # 监控:webhook 配置了才建飞书客户端,否则仅本地日志
    monitor = Monitor(
        notifier=FeishuClient(s.feishu_webhook_url, s.feishu_secret) if s.feishu_webhook_url else None,
        log_dir=s.log_dir,
    )
    chat = ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model, monitor=monitor)
    emb = EmbeddingClient(s.embedding_base_url, s.embedding_api_key, s.embedding_model, monitor=monitor)
    db = VectorDB(path=str(Path(s.data_dir) / "chroma"), dim=s.embedding_dim)
    app = build_app(RagPipeline(s, chat, emb, db, monitor=monitor))
    ResourceMonitor(s, monitor).start()
    monitor.service_started(llm_model=s.llm_model, feishu_on=bool(s.feishu_webhook_url))
    atexit.register(monitor.service_stopped)
    # 登录凭据两项都配置才启用鉴权;留空 = 无鉴权(仅建议可信内网使用)
    auth = (s.app_username, s.app_password) if s.app_username and s.app_password else None
    app.launch(server_name="0.0.0.0", server_port=7860, auth=auth)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Smoke check imports**

Run: `conda run -n nanny python -c "import main"`
Expected: 无输出、退出码 0(只验证组装链路 import 不炸,不 launch)。

- [ ] **Step 3: Update README**

1. 把"当前提供毕业论文 RAG 问答(规划中:天气/美食景点、系统日志监控、飞书异常通知)"中的"系统日志监控、飞书异常通知"从规划中移出,改为"已提供日志监控与飞书通知";
2. 新增章节「日志监控与飞书通知」,内容包含:
   - 飞书机器人创建:群设置 → 群机器人 → 添加「自定义机器人」→ 复制 Webhook 地址填入 `.env` 的 `FEISHU_WEBHOOK_URL`;若机器人开启签名校验,把密钥填入 `FEISHU_SECRET`;
   - 推送事件:文档入库(含失败)、文档删除、LLM/Embedding API 最终失败、服务启停、资源告警(CPU/GPU 过载、磁盘剩余不足、流量异常;连续 3 次超限才告警,恢复发绿色通知,持续异常每 30 分钟重报);
   - 本地日志:`LOG_DIR`(默认 `logs/nanny.log`,5MB 轮转 × 3 份);
   - 阈值均可通过 `.env` 调整(列出全部变量);
   - 已知局限:`kill -9` 不会发停止通知;GPU 监控需可选安装 `pip install pynvml`(仅 NVIDIA)。

- [ ] **Step 4: Full regression**

Run: `conda run -n nanny python -m pytest -v`
Expected: 全部 PASS(既有 9 个测试文件 + 新增 4 个)。

- [ ] **Step 5: Manual acceptance(需要真实环境,交给用户)**

按规格第 1 节成功标准手工验证:配置真实 webhook 后上传/删除文档看群里卡片;临时把 `DISK_ALERT_PERCENT` 调到 99、`MONITOR_INTERVAL_SECONDS` 调到 10 验证橙色告警与恢复;不配 webhook 验证 `logs/nanny.log` 落盘。

- [ ] **Step 6: Commit**

```bash
git add main.py README.md
git commit -m "feat: main 组装监控与飞书通知,更新 README"
```
