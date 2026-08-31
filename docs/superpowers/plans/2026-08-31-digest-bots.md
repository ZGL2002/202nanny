# 论文周报 + 科技日报资讯机器人 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 两个飞书资讯机器人——论文机器人(每天 06:00 增量抓取 arxiv AI 安全论文累积,周二 09:00 统一发送)与新闻机器人(每天 09:00 抓 20 条国内外科技新闻汇总发送)。

**Architecture:** 新增 4 个模块:`webfetch.py`(带浏览器 UA 的 GET + 退避重试)、`scheduler.py`(定时触发纯函数 + daemon 线程 + 状态文件补发)、`arxiv_digest.py`(抓取/过滤/累积/LLM 摘要/分卡推送)、`news_digest.py`(四源抓取/去重混排/LLM 综述/单卡推送);复用 FeishuClient/ChatClient/Monitor,main.py 注册三个 ScheduledTask;业务(RAG)零改动。

**Tech Stack:** Python 3.11(conda 环境 `nanny`)、标准库 urllib/xml.etree/json/threading、复用 openai 兼容 ChatClient(glm-4-flash)。

**Spec:** `docs/superpowers/specs/2026-08-31-digest-bots-design.md`

## Global Constraints

- Python 3.11,统一 conda 环境 `nanny`;测试命令:`conda run -n nanny python -m pytest -v`,全部离线(不发真实网络请求、不调真实 LLM、不推真实飞书);
- **零新依赖**(标准库 only),`requirements.txt` 不变;
- 面向用户的文案(卡片内容、日志中文描述)一律中文;
- 定时任务线程永不退出(异常吞掉记 `monitor.note`);未配置对应 webhook 的任务不构造不启动;
- 既有 87 个测试不得改动断言(新测试文件或既有文件末尾追加);
- 提交信息风格:`feat:/docs: + 中文描述`;
- 所有外部请求必须带浏览器 User-Agent(Solidot 403 教训);arxiv 请求必须带退避重试(实测限流)。

---

### Task 1: Settings 新配置项 + .env.example

**Files:**
- Modify: `nanny/config.py`(dataclass 字段区、load 赋值区)
- Modify: `.env.example`(末尾追加)
- Test: `tests/test_config.py`(末尾追加)

**Interfaces:**
- Consumes: 现有 `Settings` / `get` / `get_int` 机制。
- Produces(后续任务按名使用):`arxiv_webhook_url: str = ""`、`arxiv_secret: str = ""`、`news_webhook_url: str = ""`、`news_secret: str = ""`、`arxiv_weekday: int = 1`、`arxiv_fetch_time: str = "06:00"`、`arxiv_send_time: str = "09:00"`、`arxiv_categories: str = "cs.AI,cs.CL,cs.CR,cs.LG"`、`arxiv_keywords: str = "safety,alignment,robustness,jailbreak,red teaming,fairness,bias,guardrail,misuse,adversarial"`、`arxiv_max_papers: int = 20`、`news_send_time: str = "09:00"`、`news_max_items: int = 20`、`news_sources: str = "hn,solidot,verge,techcrunch"`。

- [ ] **Step 1: Write the failing test**

`tests/test_config.py` 末尾追加:

```python
def test_digest_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.arxiv_webhook_url == ""
    assert s.arxiv_secret == ""
    assert s.news_webhook_url == ""
    assert s.news_secret == ""
    assert s.arxiv_weekday == 1
    assert s.arxiv_fetch_time == "06:00"
    assert s.arxiv_send_time == "09:00"
    assert s.arxiv_categories == "cs.AI,cs.CL,cs.CR,cs.LG"
    assert "safety" in s.arxiv_keywords and "alignment" in s.arxiv_keywords
    assert s.arxiv_max_papers == 20
    assert s.news_send_time == "09:00"
    assert s.news_max_items == 20
    assert s.news_sources == "hn,solidot,verge,techcrunch"


def test_digest_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    for k, v in {
        "ARXIV_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/p",
        "ARXIV_SECRET": "sp",
        "NEWS_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/n",
        "ARXIV_WEEKDAY": "3",
        "ARXIV_FETCH_TIME": "07:30",
        "ARXIV_SEND_TIME": "10:00",
        "ARXIV_MAX_PAPERS": "15",
        "NEWS_MAX_ITEMS": "10",
        "NEWS_SOURCES": "hn,solidot",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.arxiv_webhook_url.endswith("hook/p")
    assert s.arxiv_secret == "sp"
    assert s.news_webhook_url.endswith("hook/n")
    assert s.arxiv_weekday == 3
    assert s.arxiv_fetch_time == "07:30"
    assert s.arxiv_send_time == "10:00"
    assert s.arxiv_max_papers == 15
    assert s.news_max_items == 10
    assert s.news_sources == "hn,solidot"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_config.py -v`
Expected: FAIL,`AttributeError: ... no attribute 'arxiv_webhook_url'`。

- [ ] **Step 3: Write minimal implementation**

`nanny/config.py` dataclass 字段区(现有监控字段之后)追加:

```python
    arxiv_webhook_url: str = ""
    arxiv_secret: str = ""
    news_webhook_url: str = ""
    news_secret: str = ""
    arxiv_weekday: int = 1  # 0=周一 … 6=周日
    arxiv_fetch_time: str = "06:00"
    arxiv_send_time: str = "09:00"
    arxiv_categories: str = "cs.AI,cs.CL,cs.CR,cs.LG"
    arxiv_keywords: str = (
        "safety,alignment,robustness,jailbreak,red teaming,"
        "fairness,bias,guardrail,misuse,adversarial"
    )
    arxiv_max_papers: int = 20
    news_send_time: str = "09:00"
    news_max_items: int = 20
    news_sources: str = "hn,solidot,verge,techcrunch"
```

`load()` 赋值区(监控配置之后、`missing` 检查之前)追加:

```python
        s.arxiv_webhook_url = get("ARXIV_WEBHOOK_URL", s.arxiv_webhook_url)
        s.arxiv_secret = get("ARXIV_SECRET", s.arxiv_secret)
        s.news_webhook_url = get("NEWS_WEBHOOK_URL", s.news_webhook_url)
        s.news_secret = get("NEWS_SECRET", s.news_secret)
        s.arxiv_weekday = get_int("ARXIV_WEEKDAY", s.arxiv_weekday)
        s.arxiv_fetch_time = get("ARXIV_FETCH_TIME", s.arxiv_fetch_time)
        s.arxiv_send_time = get("ARXIV_SEND_TIME", s.arxiv_send_time)
        s.arxiv_categories = get("ARXIV_CATEGORIES", s.arxiv_categories)
        s.arxiv_keywords = get("ARXIV_KEYWORDS", s.arxiv_keywords)
        s.arxiv_max_papers = get_int("ARXIV_MAX_PAPERS", s.arxiv_max_papers)
        s.news_send_time = get("NEWS_SEND_TIME", s.news_send_time)
        s.news_max_items = get_int("NEWS_MAX_ITEMS", s.news_max_items)
        s.news_sources = get("NEWS_SOURCES", s.news_sources)
```

`.env.example` 末尾追加:

```

# 资讯机器人(可选;对应 WEBHOOK 不填 = 该机器人不启用)
# 论文机器人:每天增量抓取 arxiv AI 安全论文,周二统一发送
ARXIV_WEBHOOK_URL=
ARXIV_SECRET=
ARXIV_WEEKDAY=1
ARXIV_FETCH_TIME=06:00
ARXIV_SEND_TIME=09:00
ARXIV_CATEGORIES=cs.AI,cs.CL,cs.CR,cs.LG
ARXIV_KEYWORDS=safety,alignment,robustness,jailbreak,red teaming,fairness,bias,guardrail,misuse,adversarial
ARXIV_MAX_PAPERS=20
# 新闻机器人:每天一档国内外科技新闻
NEWS_WEBHOOK_URL=
NEWS_SECRET=
NEWS_SEND_TIME=09:00
NEWS_MAX_ITEMS=20
NEWS_SOURCES=hn,solidot,verge,techcrunch
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_config.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/config.py .env.example tests/test_config.py
git commit -m "feat: 资讯机器人配置项"
```

---

### Task 2: webfetch(带浏览器 UA 的 GET + 退避重试)

**Files:**
- Create: `nanny/webfetch.py`
- Test: `tests/test_webfetch.py`

**Interfaces:**
- Consumes: `NannyError`(nanny/errors.py)。
- Produces(Task 5/7 依赖):`fetch_text(url: str, timeout: float = 15.0, retries: int = 3) -> str`;模块常量 `USER_AGENT`。

- [ ] **Step 1: Write the failing test**

创建 `tests/test_webfetch.py`:

```python
import urllib.error

import pytest

from nanny.errors import NannyError
from nanny.webfetch import USER_AGENT, fetch_text

URL = "https://example.com/feed"


class FakeResp:
    def __init__(self, body: str):
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_success_returns_text_with_browser_ua(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["ua"] = req.get_header("User-agent")
        captured["timeout"] = timeout
        return FakeResp("<rss>ok</rss>")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    out = fetch_text(URL)
    assert out == "<rss>ok</rss>"
    assert captured["ua"] == USER_AGENT and "Mozilla" in captured["ua"]
    assert captured["timeout"] == 15.0


def test_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr("nanny.webfetch.time.sleep", lambda s: None)
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "Rate exceeded", {}, None)  # type: ignore[arg-type]
        return FakeResp("good")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    assert fetch_text(URL) == "good"
    assert len(calls) == 3  # 2 次失败 + 第 3 次成功


def test_exhausted_retries_raises_nanny(monkeypatch):
    monkeypatch.setattr("nanny.webfetch.time.sleep", lambda s: None)

    def fake_urlopen(req, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(NannyError, match="抓取失败"):
        fetch_text(URL, retries=2)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_webfetch.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.webfetch'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/webfetch.py`:

```python
import time
import urllib.request

from .errors import NannyError

# Solidot 等站点会 403 裸 UA 请求,统一伪装浏览器
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


def fetch_text(url: str, timeout: float = 15.0, retries: int = 3) -> str:
    """带浏览器 UA 的 GET;网络/HTTP 错误按 2/4/8 秒退避重试,最终失败抛 NannyError。"""
    last_error = ""
    for attempt in range(max(1, retries)):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:  # 网络错误、HTTP 错误、超时统一退避(arxiv 限流实测教训)
            last_error = str(e)
            if attempt < retries - 1:
                time.sleep(2**attempt)
    raise NannyError(f"抓取失败({url}):{last_error}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_webfetch.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/webfetch.py tests/test_webfetch.py
git commit -m "feat: webfetch 带浏览器 UA 抓取与退避重试"
```

---

### Task 3: scheduler(定时纯函数 + TaskState + ScheduledTask)

**Files:**
- Create: `nanny/scheduler.py`
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `NannyError`、`Monitor.note`(仅异常路径调用,monitor 可为 None)。
- Produces(Task 8 依赖):
  - `parse_hhmm(text: str) -> tuple[int, int]`
  - `next_run_daily(now: datetime, hh: int, mm: int) -> datetime` / `next_run_weekly(now, weekday, hh, mm) -> datetime`
  - `prev_run_daily(now, hh, mm) -> datetime` / `prev_run_weekly(now, weekday, hh, mm) -> datetime`(最近一个已过去/当前期的应发时刻)
  - `TaskState(path: Path)`:`get(name) -> datetime | None`、`set(name, when: datetime) -> None`
  - `ScheduledTask(name, prev_time_fn: Callable[[datetime], datetime], run_fn: Callable[[], object], state: TaskState, monitor: Monitor | None = None, sleep_fn=time.sleep, check_interval: float = 30.0)`:`tick(now: datetime) -> bool`、`start() -> None`

- [ ] **Step 1: Write the failing test**

创建 `tests/test_scheduler.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_scheduler.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.scheduler'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/scheduler.py`:

```python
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
        return datetime.fromisoformat(raw) if raw else None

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_scheduler.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/scheduler.py tests/test_scheduler.py
git commit -m "feat: 通用定时器与任务状态补发"
```

---

### Task 4: arxiv 纯逻辑(Paper / PaperStore / build_query / parse_atom / filter_papers)

**Files:**
- Create: `nanny/arxiv_digest.py`(本任务只写纯逻辑部分)
- Test: `tests/test_arxiv.py`

**Interfaces:**
- Consumes: 无外部依赖(纯逻辑 + json)。
- Produces(Task 5/8 依赖):
  - `Paper(title: str, url: str, abstract: str, published: datetime)` dataclass,带 `to_dict()` / `from_dict(d)`
  - `PaperStore(path: Path)`:`add(papers: list[Paper], now: datetime | None = None) -> int`、`take(max_n: int) -> list[Paper]`(倒序取前 N 并清空全部)、`days_since_fetch(now: datetime) -> float | None`
  - `build_query(categories: list[str], keywords: list[str], since: datetime, until: datetime) -> str`
  - `parse_atom(xml_text: str) -> list[Paper]`
  - `filter_papers(papers: list[Paper], keywords: list[str], since: datetime, until: datetime, max_papers: int | None = None) -> list[Paper]`

- [ ] **Step 1: Write the failing test**

创建 `tests/test_arxiv.py`:

```python
import json
from datetime import datetime, timedelta

from nanny.arxiv_digest import (
    Paper,
    PaperStore,
    build_query,
    filter_papers,
    parse_atom,
)

NOW = datetime(2026, 8, 31, 12, 0)

ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>ArXiv query</title>
  <entry>
    <title>Jailbreak Defense\n  with Aligned Decoding</title>
    <summary>We study safety of LLMs.  Multi-line\nabstract with whitespace.</summary>
    <link rel="alternate" href="https://arxiv.org/abs/2608.00001"/>
    <link type="application/pdf" href="https://arxiv.org/pdf/2608.00001"/>
    <published>2026-08-30T08:00:00Z</published>
  </entry>
  <entry>
    <title>Cat Photos Classification</title>
    <summary>Not safety related at all.</summary>
    <link rel="alternate" href="https://arxiv.org/abs/2608.00002"/>
    <published>2026-08-29T08:00:00Z</published>
  </entry>
</feed>"""


def test_parse_atom_takes_abs_link_and_normalizes():
    papers = parse_atom(ATOM)
    assert len(papers) == 2
    p = papers[0]
    assert p.title == "Jailbreak Defense with Aligned Decoding"  # 折叠换行空白
    assert p.url == "https://arxiv.org/abs/2608.00001"  # 取可读的 abs 页而非 pdf
    assert "safety" in p.abstract
    assert p.published == datetime(2026, 8, 30, 8, 0)  # 去时区,统一本地朴素时间


def test_build_query():
    q = build_query(
        ["cs.AI", " cs.CR "],
        ["safety", "red teaming"],
        datetime(2026, 8, 24),
        datetime(2026, 8, 31),
    )
    assert "cat:cs.AI OR cat:cs.CR" in q
    assert 'all:"safety" OR all:"red teaming"' in q
    assert "submittedDate:[202608240000 TO 202608310000]" in q
    assert q.startswith("(") and "AND" in q


def test_filter_papers_keyword_and_window():
    papers = parse_atom(ATOM)
    out = filter_papers(papers, ["safety"], NOW - timedelta(days=7), NOW)
    assert [p.url for p in out] == ["https://arxiv.org/abs/2608.00001"]
    out2 = filter_papers(papers, ["safety"], NOW - timedelta(days=1), NOW)
    assert out2 == []  # 窗口外(08-30 早于窗口起点)


def test_paper_store_add_dedup_and_take(tmp_path):
    store = PaperStore(tmp_path / "arxiv_store.json")
    a = Paper("A", "https://arxiv.org/abs/1", "abs", datetime(2026, 8, 25))
    b = Paper("B", "https://arxiv.org/abs/2", "abs", datetime(2026, 8, 28))
    assert store.add([a, b], now=NOW) == 2
    assert store.add([b], now=NOW) == 0  # URL 去重
    assert store.days_since_fetch(NOW) == 0.0
    # 重启(重新加载)后仍在
    store2 = PaperStore(tmp_path / "arxiv_store.json")
    assert store2.days_since_fetch(NOW + timedelta(days=3)) == 3.0
    taken = store2.take(1)  # 倒序取最新 1 篇,并清空全部
    assert [p.title for p in taken] == ["B"]
    assert PaperStore(tmp_path / "arxiv_store.json").take(10) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_arxiv.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.arxiv_digest'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/arxiv_digest.py`:

```python
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


@dataclass
class Paper:
    title: str
    url: str
    abstract: str
    published: datetime

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "abstract": self.abstract,
            "published": self.published.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Paper":
        return cls(
            title=d["title"],
            url=d["url"],
            abstract=d["abstract"],
            published=datetime.fromisoformat(d["published"]),
        )


class PaperStore:
    """累积论文持久化;原子写,损坏文件按空存储处理(丢一期累积好过卡死)。"""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._papers: list[Paper] = []
        self._last_fetch: datetime | None = None
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                self._papers = [Paper.from_dict(p) for p in raw.get("papers", [])]
                if raw.get("last_fetch"):
                    self._last_fetch = datetime.fromisoformat(raw["last_fetch"])
            except Exception:
                self._papers, self._last_fetch = [], None

    def add(self, papers: list[Paper], now: datetime | None = None) -> int:
        """按 URL 去重追加,返回实际新增数。"""
        known = {p.url for p in self._papers}
        fresh = [p for p in papers if p.url not in known]
        self._papers.extend(fresh)
        self._last_fetch = now or datetime.now()
        self._save()
        return len(fresh)

    def take(self, max_n: int) -> list[Paper]:
        """按提交时间倒序取前 N 篇,并清空全部存储(发送语义)。"""
        chosen = sorted(self._papers, key=lambda p: p.published, reverse=True)[: max(0, max_n)]
        self._papers = []
        self._save()
        return chosen

    def days_since_fetch(self, now: datetime) -> float | None:
        if self._last_fetch is None:
            return None
        return (now - self._last_fetch).total_seconds() / 86400

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "papers": [p.to_dict() for p in self._papers],
            "last_fetch": self._last_fetch.isoformat() if self._last_fetch else None,
        }
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)


def build_query(categories: list[str], keywords: list[str], since: datetime, until: datetime) -> str:
    """arxiv API 查询:类别 OR + 关键词 OR + 提交时间窗(关键词进 API 预筛,避免全量拉取)。"""
    cats = " OR ".join(f"cat:{c.strip()}" for c in categories if c.strip())
    kws = " OR ".join(f'all:"{k.strip()}"' for k in keywords if k.strip())
    fmt = "%Y%m%d%H%M"
    return f"({cats}) AND ({kws}) AND submittedDate:[{since.strftime(fmt)} TO {until.strftime(fmt)}]"


def parse_atom(xml_text: str) -> list[Paper]:
    root = ET.fromstring(xml_text)
    papers: list[Paper] = []
    for entry in root.findall("a:entry", _ATOM_NS):
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", _ATOM_NS)).strip()
        abstract = re.sub(r"\s+", " ", entry.findtext("a:summary", "", _ATOM_NS)).strip()
        url = ""
        for link in entry.findall("a:link", _ATOM_NS):
            href = link.get("href", "")
            if link.get("type") == "application/pdf" and href:
                continue  # 优先可读的 abs 页
            if href and (link.get("rel") in (None, "alternate")):
                url = href
                break
        if not url:  # 没有 alternate 时退而求其次用 pdf 链接
            for link in entry.findall("a:link", _ATOM_NS):
                if link.get("href"):
                    url = link.get("href", "")
                    break
        published = entry.findtext("a:published", "", _ATOM_NS)
        try:
            dt = datetime.fromisoformat(published.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            dt = datetime.min
        if title and url:
            papers.append(Paper(title=title, url=url, abstract=abstract, published=dt))
    return papers


def filter_papers(
    papers: list[Paper],
    keywords: list[str],
    since: datetime,
    until: datetime,
    max_papers: int | None = None,
) -> list[Paper]:
    """本地复核:时间窗内且标题+摘要小写含任一关键词(API 的 all: 会匹配作者等元数据)。"""
    kws = [k.strip().lower() for k in keywords if k.strip()]

    def hit(p: Paper) -> bool:
        text = f"{p.title} {p.abstract}".lower()
        return any(k in text for k in kws)

    out = [p for p in papers if since <= p.published <= until and hit(p)]
    out.sort(key=lambda p: p.published, reverse=True)
    return out[:max_papers] if max_papers else out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_arxiv.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/arxiv_digest.py tests/test_arxiv.py
git commit -m "feat: arxiv 论文解析/过滤/累积存储纯逻辑"
```

---

### Task 5: arxiv 编排(summarize / fetch_daily / run_arxiv_digest / __main__)

**Files:**
- Modify: `nanny/arxiv_digest.py`(末尾追加编排部分,导入区补充)
- Test: `tests/test_arxiv.py`(末尾追加)

**Interfaces:**
- Consumes: `fetch_text`(Task 2)、`ChatClient.chat(system, user) -> str`、`FeishuClient.send(level, title, lines) -> bool`、`Monitor.note`、Task 4 全部纯逻辑。
- Produces(Task 8 依赖):
  - `summarize(papers: list[Paper], chat) -> tuple[list[str | None], str | None]`
  - `fetch_daily(settings, store: PaperStore | None = None, monitor=None, now: datetime | None = None) -> int`
  - `run_arxiv_digest(settings, chat, feishu, monitor=None, store: PaperStore | None = None) -> None`
  - `python -m nanny.arxiv_digest` 手动验收入口。

- [ ] **Step 1: Write the failing test**

`tests/test_arxiv.py` 末尾追加(导入区补 `import pytest`、`import nanny.arxiv_digest as arxiv`、`from nanny.config import Settings`):

```python
class FakeChat:
    """按调用次数依次返回预设回复;raise_at 触发异常验证降级。"""

    def __init__(self, replies=None, raise_at=None):
        self.replies = list(replies or [])
        self.raise_at = raise_at
        self.calls = []

    def chat(self, system, user):
        self.calls.append(user)
        if self.raise_at is not None and len(self.calls) > self.raise_at:
            raise RuntimeError("LLM down")
        return self.replies.pop(0) if self.replies else "默认回复"


class FakeFeishu:
    def __init__(self):
        self.sent = []

    def send(self, level, title, lines):
        self.sent.append((level, title, list(lines)))
        return True


class FakeMonitor:
    def __init__(self):
        self.notes = []

    def note(self, message):
        self.notes.append(message)


def _paper(n, day, title=None):
    return Paper(title or f"Paper {n}", f"https://arxiv.org/abs/{n}", "about safety", datetime(2026, 8, 20 + day))


def test_fetch_daily_dedup_and_window(monkeypatch, tmp_path):
    monkeypatch.setattr(arxiv, "fetch_text", lambda url: ATOM)
    store = PaperStore(tmp_path / "s.json")
    s = Settings(arxiv_categories="cs.AI", arxiv_keywords="safety")
    # NOW-2天窗口覆盖两篇 fixture;关键词过滤掉猫片那篇
    assert arxiv.fetch_daily(s, store=store, now=NOW) == 1
    assert arxiv.fetch_daily(s, store=store, now=NOW) == 0  # 第二次 URL 去重


def test_fetch_daily_failure_raises(monkeypatch, tmp_path):
    def boom(url):
        raise arxiv.NannyError("抓取失败:xxx")

    monkeypatch.setattr(arxiv, "fetch_text", boom)
    store = PaperStore(tmp_path / "s.json")

    with pytest.raises(arxiv.NannyError):
        arxiv.fetch_daily(Settings(arxiv_keywords="safety"), store=store, now=NOW)
    assert store.days_since_fetch(NOW) is None  # 失败不更新 last_fetch


def test_run_digest_multi_cards_and_clear(tmp_path):
    papers = [_paper(1, 1), _paper(2, 2), _paper(3, 3), _paper(4, 4), _paper(5, 5), _paper(6, 6)]
    chat = FakeChat(replies=["1. 摘要一\n2. 摘要二\n3. 摘要三\n4. 摘要四\n5. 摘要五", "6. 摘要六", "本周综述文本"])
    feishu = FakeFeishu()
    store = PaperStore(tmp_path / "s.json")
    store.add(papers, now=NOW)
    s = Settings(arxiv_max_papers=20)
    arxiv.run_arxiv_digest(s, chat, feishu, store=store)
    assert len(feishu.sent) == 3  # 综述卡 + 2 张列表卡(5 篇/卡)
    assert "周报" in feishu.sent[0][1] and "共 6 篇" in feishu.sent[0][1]
    assert "本周综述文本" in feishu.sent[0][2][0]
    assert "https://arxiv.org/abs/6" in feishu.sent[1][2][0]  # 最新(08-26)排在第一
    assert "摘要一" in feishu.sent[1][2][1]
    assert store.take(10) == []  # 发送后存储已清空


def test_run_digest_llm_failure_degrades(tmp_path):
    store = PaperStore(tmp_path / "s.json")
    store.add([_paper(1, 1)], now=NOW)
    feishu = FakeFeishu()
    arxiv.run_arxiv_digest(Settings(), FakeChat(raise_at=0), feishu, store=store)
    assert len(feishu.sent) == 2  # 综述缺失并入首卡说明 + 1 张列表卡,推送不中断
    assert "综述" in "".join(feishu.sent[0][2][0]) or "综述" in feishu.sent[0][2][0]
    assert "https://arxiv.org/abs/1" in feishu.sent[1][2][0]


def test_run_digest_empty_week(tmp_path):
    feishu = FakeFeishu()
    arxiv.run_arxiv_digest(Settings(), FakeChat(), feishu, store=PaperStore(tmp_path / "s.json"))
    assert len(feishu.sent) == 1 and "未检索到" in feishu.sent[0][2][0]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_arxiv.py -v`
Expected: 新增测试 FAIL,`AttributeError: module 'nanny.arxiv_digest' has no attribute 'fetch_daily'`。

- [ ] **Step 3: Write minimal implementation**

`nanny/arxiv_digest.py` 导入区补充:

```python
import urllib.parse
from datetime import timedelta

from .config import Settings
from .errors import NannyError
from .feishu import FeishuClient
from .llm import ChatClient
from .monitor import Monitor
from .webfetch import fetch_text
```

文件末尾追加:

```python
_BATCH = 5
_API = "https://export.arxiv.org/api/query"


def _summarize_batch(chat: ChatClient, batch: list[Paper]) -> list[str | None]:
    prompt = "\n".join(
        f"{i + 1}. {p.title}\n   摘要:{p.abstract[:600]}" for i, p in enumerate(batch)
    )
    text = chat.chat(
        "你是论文摘要助手。对下面每篇论文各输出一行:编号. 一句中文摘要(不超过 40 字,说清它做了什么)。"
        "只输出这些行,不要任何其他内容。",
        prompt,
    )
    result: list[str | None] = [None] * len(batch)
    for line in text.strip().splitlines():
        m = re.match(r"^(\d+)[.、:]\s*(.+)$", line.strip())
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(batch):
                result[idx] = m.group(2)[:60]
    return result


def summarize(papers: list[Paper], chat: ChatClient) -> tuple[list[str | None], str | None]:
    """逐篇一句中文摘要(每 5 篇一次调用)+ 全部标题→本周综述;任何失败降级为 None,不抛出。"""
    abstracts: list[str | None] = [None] * len(papers)
    for i in range(0, len(papers), _BATCH):
        try:
            abstracts[i : i + _BATCH] = _summarize_batch(chat, papers[i : i + _BATCH])
        except Exception:
            continue
    overview: str | None = None
    try:
        titles = "\n".join(f"{i + 1}. {p.title}" for i, p in enumerate(papers))
        overview = chat.chat(
            "你是论文周报助手。根据论文标题归纳本周 AI 安全研究的 3-5 句中文趋势综述,"
            "不要罗列标题,直接输出综述正文。",
            titles,
        ).strip() or None
    except Exception:
        pass
    return abstracts, overview


def fetch_daily(
    settings: Settings,
    store: PaperStore | None = None,
    monitor: Monitor | None = None,
    now: datetime | None = None,
) -> int:
    """每日增量抓取:窗口近 2 天(重叠一天防漏);停机超 1 天则拉宽到距上次抓取天数,上限 7 天。"""
    now = now or datetime.now()
    store = store or PaperStore(Path(settings.data_dir) / "arxiv_store.json")
    days = store.days_since_fetch(now)
    window = 2.0
    if days is not None and days > 1:
        window = min(days, 7.0)
        if days > 7 and monitor:
            monitor.note(f"距上次论文抓取 {days:.0f} 天,超过 7 天窗口的部分放弃")
    since = now - timedelta(days=window)
    query = build_query(
        [c for c in settings.arxiv_categories.split(",")],
        [k for k in settings.arxiv_keywords.split(",")],
        since,
        now,
    )
    url = f"{_API}?search_query={urllib.parse.quote(query)}&sortBy=submittedDateDesc&max_results=200"
    papers = filter_papers(
        parse_atom(fetch_text(url)),
        settings.arxiv_keywords.split(","),
        since,
        now,
    )
    return store.add(papers, now=now)


def run_arxiv_digest(
    settings: Settings,
    chat: ChatClient,
    feishu: FeishuClient,
    monitor: Monitor | None = None,
    store: PaperStore | None = None,
) -> None:
    """周二发送:取累积最新 N 篇 → LLM 摘要 → 分卡推送 → 清空存储。"""
    store = store or PaperStore(Path(settings.data_dir) / "arxiv_store.json")
    papers = store.take(settings.arxiv_max_papers)
    today = datetime.now()
    if not papers:
        feishu.send("info", "📚 AI 安全论文周报", ["本期未检索到相关论文,下周二见。"])
        return
    abstracts, overview = summarize(papers, chat)
    range_label = f"{(today - timedelta(days=6)).strftime('%m-%d')}–{today.strftime('%m-%d')}"
    head = overview or "本期综述生成失败,可直接浏览下方论文列表。"
    feishu.send("info", f"📚 AI 安全论文周报({range_label},共 {len(papers)} 篇)",
                [head, "按提交时间倒序,标题可点击查看原文。"])
    for i in range(0, len(papers), _BATCH):
        chunk = papers[i : i + _BATCH]
        lines: list[str] = []
        for j, p in enumerate(chunk):
            idx = i + j + 1
            lines.append(f"**{idx}. [{p.title}]({p.url})**")
            if abstracts[idx - 1]:
                lines.append(abstracts[idx - 1])  # type: ignore[index]
        feishu.send("info", f"📚 论文列表({i // _BATCH + 1}/{(len(papers) + _BATCH - 1) // _BATCH})", lines)
    if monitor:
        monitor.note(f"论文周报已发送:{len(papers)} 篇")


if __name__ == "__main__":
    s = Settings.load()
    if not s.arxiv_webhook_url:
        raise SystemExit("未配置 ARXIV_WEBHOOK_URL,请参考 .env.example")
    _monitor = Monitor(None, log_dir=s.log_dir)
    _chat = ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model)
    _feishu = FeishuClient(s.arxiv_webhook_url, s.arxiv_secret)
    _store = PaperStore(Path(s.data_dir) / "arxiv_store.json")
    _n = fetch_daily(s, store=_store, monitor=_monitor)
    _monitor.note(f"手动抓取新增 {_n} 篇")
    run_arxiv_digest(s, _chat, _feishu, monitor=_monitor, store=_store)
```

(`Settings/ChatClient/FeishuClient/Monitor` 均已在文件顶部导入,`__main__` 块直接使用,不再局部导入。)

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_arxiv.py -v`
Expected: 全部 PASS(含 Task 4 测试)。

- [ ] **Step 5: Commit**

```bash
git add nanny/arxiv_digest.py tests/test_arxiv.py
git commit -m "feat: 论文周报抓取/摘要/推送编排"
```

---

### Task 6: news 纯逻辑(NewsItem / parse_feed / parse_hn / normalize_url / mix_news)

**Files:**
- Create: `nanny/news_digest.py`(本任务只写纯逻辑部分)
- Test: `tests/test_news.py`

**Interfaces:**
- Consumes: 无。
- Produces(Task 7/8 依赖):
  - `NewsItem(title: str, url: str, source: str, score: int = 0)` dataclass
  - `parse_feed(xml_text: str, source: str) -> list[NewsItem]`(RSS 2.0 与 Atom 通吃)
  - `parse_hn(json_text: str) -> list[NewsItem]`(source 固定 "Hacker News",按 points 降序)
  - `normalize_url(url: str) -> str`(协议归一 + 去 query/fragment/尾斜杠)
  - `mix_news(items_by_source: dict[str, list[NewsItem]], total: int) -> list[NewsItem]`(去重 + 各源轮转)

- [ ] **Step 1: Write the failing test**

创建 `tests/test_news.py`:

```python
from nanny.news_digest import NewsItem, mix_news, normalize_url, parse_feed, parse_hn

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Solidot</title>
  <item><title>量子计算机新突破</title><link>https://www.solidot.org/story/1</link></item>
  <item><title>Linux 内核发布</title><link>https://www.solidot.org/story/2?from=rss</link></item>
  <item><title>无链接条目</title></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>The Verge</title>
  <entry>
    <title>iPhone 20 review</title>
    <link rel="alternate" href="https://www.theverge.com/iphone-20"/>
    <published>2026-08-30T10:00:00Z</published>
  </entry>
</feed>"""

HN_JSON = """{"hits": [
  {"title": "Show HN: A new database", "url": "https://example.com/db", "points": 350, "objectID": "1"},
  {"title": "Ask HN: 无外链讨论", "url": null, "points": 120, "objectID": "2"}
]}"""


def test_parse_feed_rss_and_atom():
    rss = parse_feed(RSS, "Solidot")
    assert [(i.title, i.url) for i in rss] == [
        ("量子计算机新突破", "https://www.solidot.org/story/1"),
        ("Linux 内核发布", "https://www.solidot.org/story/2?from=rss"),  # link 原样保留,去重时再归一
    ]
    atom = parse_feed(ATOM, "The Verge")
    assert atom[0].url == "https://www.theverge.com/iphone-20"


def test_parse_hn_falls_back_to_discussion_page():
    items = parse_hn(HN_JSON)
    assert items[0].score == 350 and items[0].source == "Hacker News"
    assert items[1].url == "https://news.ycombinator.com/item?id=2"  # 无外链用讨论页


def test_normalize_url():
    assert normalize_url("https://a.com/x/") == "http://a.com/x"
    assert normalize_url("http://a.com/x?utm=1#top") == "http://a.com/x"
    assert normalize_url("https://a.com/x") == normalize_url("http://a.com/x/")


def test_mix_news_round_robin_and_dedupe():
    a = [NewsItem(f"A{i}", f"http://a.com/{i}", "A") for i in range(3)]
    b = [NewsItem(f"B{i}", f"http://b.com/{i}", "B") for i in range(3)]
    dup = NewsItem("A0 重复", "https://a.com/0", "B")  # 与 A0 同 URL(协议/尾斜杠差异)
    out = mix_news({"a": a, "b": b + [dup]}, 4)
    assert [i.title for i in out] == ["A0", "B0", "A1", "B1"]  # 轮转 + 去重
    out2 = mix_news({"a": a, "b": b}, 10)
    assert len(out2) == 6  # 凑不满时全给
    assert mix_news({}, 5) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_news.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'nanny.news_digest'`。

- [ ] **Step 3: Write minimal implementation**

创建 `nanny/news_digest.py`:

```python
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass
class NewsItem:
    title: str
    url: str
    source: str
    score: int = 0


def parse_feed(xml_text: str, source: str) -> list[NewsItem]:
    """RSS 2.0(channel/item)与 Atom(feed/entry)通吃,只取 title 与 link。"""
    root = ET.fromstring(xml_text)
    out: list[NewsItem] = []
    if root.tag == _ATOM + "feed":
        for entry in root.findall(_ATOM + "entry"):
            title = (entry.findtext(_ATOM + "title") or "").strip()
            url = ""
            for link in entry.findall(_ATOM + "link"):
                href = link.get("href", "")
                if href and link.get("rel") in (None, "alternate"):
                    url = href
                    break
            if title and url:
                out.append(NewsItem(title=title, url=url, source=source))
    else:
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title and link:
                out.append(NewsItem(title=title, url=link, source=source))
    return out


def parse_hn(json_text: str) -> list[NewsItem]:
    data = json.loads(json_text)
    out: list[NewsItem] = []
    for hit in data.get("hits", []):
        title = (hit.get("title") or "").strip()
        if not title:
            continue
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
        out.append(NewsItem(title=title, url=url, source="Hacker News", score=int(hit.get("points") or 0)))
    out.sort(key=lambda i: i.score, reverse=True)  # 按热度降序,轮转混排的源内顺序
    return out


def normalize_url(url: str) -> str:
    """URL 归一(去协议差异/query/fragment/尾斜杠),仅用于去重判定。"""
    u = url.strip()
    if u.startswith("https://"):
        u = "http://" + u[len("https://"):]
    u = u.split("#", 1)[0].split("?", 1)[0]
    return u.rstrip("/")


def mix_news(items_by_source: dict[str, list[NewsItem]], total: int) -> list[NewsItem]:
    """URL 去重后各源轮转各取一条,直到凑满 total(国内外来源均衡)。"""
    queues = [list(items) for items in items_by_source.values() if items]
    seen: set[str] = set()
    out: list[NewsItem] = []
    while queues and len(out) < total:
        progressed = False
        for q in list(queues):
            while q:
                item = q.pop(0)
                key = normalize_url(item.url)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
                    progressed = True
                    break
            if not q:
                queues.remove(q)
        if not progressed:
            break  # 全部源都已耗尽
    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_news.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add nanny/news_digest.py tests/test_news.py
git commit -m "feat: 新闻源解析/URL 归一/轮转混排纯逻辑"
```

---

### Task 7: news 编排(源注册表 / run_news_digest / __main__)

**Files:**
- Modify: `nanny/news_digest.py`(末尾追加,导入区补充)
- Test: `tests/test_news.py`(末尾追加)

**Interfaces:**
- Consumes: `fetch_text`(Task 2)、`ChatClient.chat`、`FeishuClient.send`、`Monitor.note`、`NannyError`、Task 6 纯逻辑、`Settings.news_*` 字段(Task 1)。
- Produces(Task 8 依赖):
  - `known_sources() -> list[str]`
  - `run_news_digest(settings, chat, feishu, monitor=None) -> None`
  - `python -m nanny.news_digest` 手动验收入口。

- [ ] **Step 1: Write the failing test**

`tests/test_news.py` 末尾追加(导入区补 `import nanny.news_digest as news`、`from nanny.config import Settings`):

```python
class FakeChat:
    def __init__(self, reply="今日热点综述。"):
        self.reply = reply
        self.calls = []

    def chat(self, system, user):
        self.calls.append(user)
        return self.reply


class FakeFeishu:
    def __init__(self):
        self.sent = []

    def send(self, level, title, lines):
        self.sent.append((level, title, list(lines)))
        return True


class FakeMonitor:
    def __init__(self):
        self.notes = []

    def note(self, message):
        self.notes.append(message)


def test_known_sources_registry():
    assert set(news.known_sources()) >= {"hn", "solidot", "verge", "techcrunch"}


def test_run_digest_single_card(monkeypatch):
    monkeypatch.setattr(news, "fetch_text", lambda url: HN_JSON if "algolia" in url else RSS)
    chat = FakeChat()
    feishu = FakeFeishu()
    s = Settings(news_sources="hn,solidot", news_max_items=4)
    news.run_news_digest(s, chat, feishu)
    assert len(feishu.sent) == 1  # 单卡
    level, title, lines = feishu.sent[0]
    assert "科技日报" in title and level == "info"
    assert lines[0] == "今日热点综述。"
    joined = "\n".join(lines)
    assert "Show HN: A new database" in joined and "量子计算机新突破" in joined
    assert "|Hacker News" in joined and "|Solidot" in joined
    assert len(chat.calls) == 1  # 只调一次 LLM(综述)


def test_run_digest_one_source_fails_others_survive(monkeypatch):
    def flaky(url):
        if "algolia" in url:
            raise news.NannyError("抓取失败:hn")
        return RSS

    monkeypatch.setattr(news, "fetch_text", flaky)
    m = FakeMonitor()
    feishu = FakeFeishu()
    s = Settings(news_sources="hn,solidot")
    news.run_news_digest(s, FakeChat(), feishu, monitor=m)
    assert any("hn" in n for n in m.notes)  # 失败被记录
    assert len(feishu.sent) == 1 and "量子计算机" in "\n".join(feishu.sent[0][2])


def test_run_digest_all_sources_fail_no_card(monkeypatch):
    def boom(url):
        raise news.NannyError("抓取失败:x")

    monkeypatch.setattr(news, "fetch_text", boom)
    m = FakeMonitor()
    feishu = FakeFeishu()
    news.run_news_digest(Settings(), FakeChat(), feishu, monitor=m)
    assert feishu.sent == []
    assert any("全部新闻源" in n for n in m.notes)


def test_run_digest_llm_failure_omits_overview(monkeypatch):
    monkeypatch.setattr(news, "fetch_text", lambda url: RSS)

    def _raise(system, user):
        raise RuntimeError("LLM down")

    chat = FakeChat()
    chat.chat = _raise
    feishu = FakeFeishu()
    news.run_news_digest(Settings(news_sources="solidot", news_max_items=2), chat, feishu)
    assert len(feishu.sent) == 1
    assert feishu.sent[0][2][0].startswith("[")  # 综述省略,首行直接是新闻
```

- [ ] **Step 2: Run test to verify it fails**

Run: `conda run -n nanny python -m pytest tests/test_news.py -v`
Expected: 新增测试 FAIL,`AttributeError: module 'nanny.news_digest' has no attribute 'run_news_digest'`。

- [ ] **Step 3: Write minimal implementation**

`nanny/news_digest.py` 导入区补充:

```python
from datetime import datetime
from typing import Callable

from .config import Settings
from .errors import NannyError
from .feishu import FeishuClient
from .llm import ChatClient
from .monitor import Monitor
from .webfetch import fetch_text
```

文件末尾追加:

```python
_SOURCES: dict[str, Callable[[], list[NewsItem]]] = {}


def register(name: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        _SOURCES[name] = fn
        return fn

    return deco


@register("hn")
def _fetch_hn() -> list[NewsItem]:
    return parse_hn(fetch_text("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30"))


@register("solidot")
def _fetch_solidot() -> list[NewsItem]:
    return parse_feed(fetch_text("https://www.solidot.org/index.rss"), "Solidot")


@register("verge")
def _fetch_verge() -> list[NewsItem]:
    return parse_feed(fetch_text("https://www.theverge.com/rss/index.xml"), "The Verge")


@register("techcrunch")
def _fetch_techcrunch() -> list[NewsItem]:
    return parse_feed(fetch_text("https://techcrunch.com/feed/"), "TechCrunch")


def known_sources() -> list[str]:
    return sorted(_SOURCES)


def run_news_digest(
    settings: Settings,
    chat: ChatClient,
    feishu: FeishuClient,
    monitor: Monitor | None = None,
) -> None:
    """每日执行:抓取启用源 → 去重混排取 N 条 → LLM 综述 → 单卡推送。"""
    by_source: dict[str, list[NewsItem]] = {}
    for name in (s.strip() for s in settings.news_sources.split(",")):
        if not name:
            continue
        fn = _SOURCES.get(name)
        if fn is None:
            raise NannyError(f"未知新闻源:{name}(可选:{'、'.join(known_sources())})")
        try:
            by_source[name] = fn()
        except Exception as e:  # 单源失败跳过,不拖垮整期
            if monitor:
                monitor.note(f"新闻源 {name} 抓取失败(已跳过):{e}")
    if not by_source:
        if monitor:
            monitor.note("全部新闻源抓取失败,本期科技日报跳过")
        return
    items = mix_news(by_source, settings.news_max_items)
    overview: str | None = None
    try:
        titles = "\n".join(f"- [{it.source}] {it.title}" for it in items)
        overview = chat.chat(
            "你是科技新闻编辑。根据今天的新闻标题,用中文归纳 3-5 句今日热点(按主题组织,提到具体事件),"
            "直接输出归纳正文。",
            titles,
        ).strip() or None
    except Exception:
        pass
    lines = ([overview] if overview else []) + [f"[{it.title}]({it.url})|{it.source}" for it in items]
    feishu.send("info", f"📰 科技日报 {datetime.now().strftime('%Y-%m-%d')}", lines)
    if monitor:
        monitor.note(f"科技日报已发送:{len(items)} 条(来源:{','.join(by_source)})")


if __name__ == "__main__":
    s = Settings.load()
    if not s.news_webhook_url:
        raise SystemExit("未配置 NEWS_WEBHOOK_URL,请参考 .env.example")
    run_news_digest(
        s,
        ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model),
        FeishuClient(s.news_webhook_url, s.news_secret),
        Monitor(None, log_dir=s.log_dir),
    )
```

(`Settings/ChatClient/FeishuClient/Monitor` 均已在文件顶部导入。)

- [ ] **Step 4: Run test to verify it passes**

Run: `conda run -n nanny python -m pytest tests/test_news.py -v`
Expected: 全部 PASS(含 Task 6 测试)。

- [ ] **Step 5: Commit**

```bash
git add nanny/news_digest.py tests/test_news.py
git commit -m "feat: 科技日报四源抓取与单卡推送编排"
```

---

### Task 8: main.py 组装 + README + 全量验证

**Files:**
- Modify: `main.py`(监控组装之后追加资讯机器人组装)
- Modify: `README.md`(新增章节)
- Test: 无新测试(main 组装不可离线单测);验证 = 全量回归 + import 冒烟

**Interfaces:**
- Consumes: Task 1 配置字段、Task 3 `parse_hhmm/prev_run_daily/prev_run_weekly/TaskState/ScheduledTask`、Task 5 `fetch_daily/run_arxiv_digest/PaperStore`、Task 7 `run_news_digest/known_sources`。
- Produces: 完整可运行服务,满足规格第 1 节成功标准。

- [ ] **Step 1: Modify main.py**

导入区追加:

```python
from nanny import arxiv_digest, news_digest
from nanny.arxiv_digest import PaperStore, fetch_daily, run_arxiv_digest
from nanny.news_digest import known_sources, run_news_digest
from nanny.scheduler import ScheduledTask, TaskState, parse_hhmm, prev_run_daily, prev_run_weekly
```

`main()` 中,在 `atexit.register(monitor.service_stopped)` 之后、auth/launch 之前追加:

```python
    # 资讯机器人:论文(每日抓取累积 + 周二发送)与新闻(每日一期);未配置 webhook 的不启动
    state = TaskState(Path(s.data_dir) / "digest_state.json")
    if s.arxiv_webhook_url:
        paper_feishu = FeishuClient(s.arxiv_webhook_url, s.arxiv_secret)
        paper_store = PaperStore(Path(s.data_dir) / "arxiv_store.json")
        fh, fm = parse_hhmm(s.arxiv_fetch_time)
        sh, sm = parse_hhmm(s.arxiv_send_time)
        ScheduledTask(
            "arxiv-fetch",
            lambda now: prev_run_daily(now, fh, fm),
            lambda: fetch_daily(s, store=paper_store, monitor=monitor),
            state,
            monitor,
        ).start()
        ScheduledTask(
            "arxiv-send",
            lambda now: prev_run_weekly(now, s.arxiv_weekday, sh, sm),
            lambda: run_arxiv_digest(s, chat, paper_feishu, monitor, store=paper_store),
            state,
            monitor,
        ).start()
    if s.news_webhook_url:
        unknown = [x for x in (y.strip() for y in s.news_sources.split(",")) if x and x not in known_sources()]
        if unknown:
            raise SystemExit(f"未知新闻源:{'、'.join(unknown)}(可选:{'、'.join(known_sources())})")
        news_feishu = FeishuClient(s.news_webhook_url, s.news_secret)
        nh, nm = parse_hhmm(s.news_send_time)
        ScheduledTask(
            "news",
            lambda now: prev_run_daily(now, nh, nm),
            lambda: run_news_digest(s, chat, news_feishu, monitor),
            state,
            monitor,
        ).start()
```

(`FeishuClient` 已在现有 import 中;`from nanny.feishu import FeishuClient` 已存在则不重复。)

- [ ] **Step 2: Smoke check**

Run: `conda run -n nanny python -c "import main"`
Expected: 退出码 0,无输出。

- [ ] **Step 3: Update README**

1. 顶部功能描述追加"论文周报与科技日报机器人";
2. 新增「论文周报与科技日报」一节,内容:
   - 两个机器人的创建方式同监控机器人(群设置 → 群机器人 → 自定义机器人),分别把 webhook 填入 `ARXIV_WEBHOOK_URL` / `NEWS_WEBHOOK_URL`(签名校验填对应 SECRET);
   - 节奏说明:论文每天 06:00 增量抓取累积(`ARXIV_FETCH_TIME`),每周二 09:00(`ARXIV_WEEKDAY`/`ARXIV_SEND_TIME`)统一发送最新 20 篇(`ARXIV_MAX_PAPERS`);新闻每天 09:00 发送 20 条(`NEWS_SEND_TIME`/`NEWS_MAX_ITEMS`);
   - 筛选口径与来源:论文按 arxiv 类别 + 关键词(两个变量可配);新闻默认 HN/Solidot/The Verge/TechCrunch(`NEWS_SOURCES` 可删减);
   - 手动验收:配好 webhook 后执行 `conda run -n nanny python -m nanny.arxiv_digest` 或 `conda run -n nanny python -m nanny.news_digest` 立即出一期;
   - 已知局限:Telegram(服务器网络不可达)与 Twitter/X(无免费 API)不支持;服务停机期间的论文抓取在下次启动按"距上次抓取天数"拉宽窗口补抓(上限 7 天);错过的发送在下次启动时补发最近一期,发送失败则本期放弃。

- [ ] **Step 4: Full regression**

Run: `conda run -n nanny python -m pytest -q`
Expected: 全部 PASS(87 既有 + 新增约 25 个)。

- [ ] **Step 5: Manual acceptance(真实环境,交由用户)**

配置真实 webhook 后:`python -m nanny.news_digest` 立即出日报;`python -m nanny.arxiv_digest` 出周报(首次会先抓取再发送);把 `NEWS_SEND_TIME` 设为几分钟后重启服务,验证到点自动推送与重启不重发。

- [ ] **Step 6: Commit**

```bash
git add main.py README.md
git commit -m "feat: main 组装资讯机器人定时任务,更新 README"
```
