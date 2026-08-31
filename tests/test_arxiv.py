import json
from datetime import datetime, timedelta

import pytest

import nanny.arxiv_digest as arxiv
from nanny.arxiv_digest import (
    Paper,
    PaperStore,
    build_query,
    filter_papers,
    parse_atom,
)
from nanny.config import Settings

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
    <summary>Not relevant to LLM defense at all.</summary>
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
    monkeypatch.setattr(arxiv, "fetch_text", lambda url, **kw: ATOM)
    store = PaperStore(tmp_path / "s.json")
    s = Settings(arxiv_categories="cs.AI", arxiv_keywords="safety")
    # NOW-2天窗口覆盖两篇 fixture;关键词过滤掉猫片那篇
    assert arxiv.fetch_daily(s, store=store, now=NOW) == 1
    assert arxiv.fetch_daily(s, store=store, now=NOW) == 0  # 第二次 URL 去重


def test_fetch_daily_failure_raises(monkeypatch, tmp_path):
    def boom(url, **kw):
        raise arxiv.NannyError("抓取失败:xxx")

    monkeypatch.setattr(arxiv, "fetch_text", boom)
    store = PaperStore(tmp_path / "s.json")

    with pytest.raises(arxiv.NannyError):
        arxiv.fetch_daily(Settings(arxiv_keywords="safety"), store=store, now=NOW)
    assert store.days_since_fetch(NOW) is None  # 失败不更新 last_fetch


def test_fetch_daily_window_floored_and_capped(monkeypatch, tmp_path):
    urls = []

    def spy(url, **kw):
        urls.append(url)
        return ATOM

    monkeypatch.setattr(arxiv, "fetch_text", spy)
    s = Settings(arxiv_keywords="safety")
    # 停机 1.5 天:窗口下限 2 天,保住「重叠一天防漏」的余量
    store = PaperStore(tmp_path / "s.json")
    store.add([_paper(1, 1)], now=NOW - timedelta(days=1.5))
    arxiv.fetch_daily(s, store=store, now=NOW)
    assert "202608291200" in urls[0]  # 窗口起点 = NOW - 2 天,而非 1.5 天
    # 停机 10 天:窗口拉宽但封顶 7 天
    urls.clear()
    store.add([_paper(2, 2)], now=NOW - timedelta(days=10))
    arxiv.fetch_daily(s, store=store, now=NOW)
    assert "202608241200" in urls[0]  # 窗口起点 = NOW - 7 天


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


class FlakyFeishu(FakeFeishu):
    """按 send 调用次数依次返回 ok 序列;耗尽后沿用最后一个值。"""

    def __init__(self, ok_sequence):
        super().__init__()
        self.ok_sequence = list(ok_sequence)

    def send(self, level, title, lines):
        super().send(level, title, lines)  # 保留 sent 记录
        if len(self.ok_sequence) > 1:
            return self.ok_sequence.pop(0)
        return self.ok_sequence[0]


def test_run_digest_all_sends_fail_refills_store(tmp_path):
    store = PaperStore(tmp_path / "s.json")
    store.add([_paper(n, n) for n in range(1, 7)], now=NOW)
    monitor = FakeMonitor()
    arxiv.run_arxiv_digest(Settings(), FakeChat(), FlakyFeishu([False]), monitor, store=store)
    # 全部卡片失败:本周论文回填存储(下周二重试),并如实记录
    assert [p.url for p in store.take(10)] == [f"https://arxiv.org/abs/{n}" for n in (6, 5, 4, 3, 2, 1)]
    assert any("推送全部失败" in note for note in monitor.notes)


def test_run_digest_partial_send_notes_counts(tmp_path):
    store = PaperStore(tmp_path / "s.json")
    store.add([_paper(n, n) for n in range(1, 7)], now=NOW)
    monitor = FakeMonitor()
    # 3 张卡:首卡(综述)成功,两张列表卡失败
    arxiv.run_arxiv_digest(Settings(), FakeChat(), FlakyFeishu([True, False]), monitor, store=store)
    assert any("1/3 张卡片成功" in note for note in monitor.notes)
    assert store.take(10) == []  # 部分成功不回填,存储保持清空


def test_fetch_daily_uses_patient_retries(monkeypatch, tmp_path):
    seen = {}

    def fake_fetch(url, timeout=15.0, retries=3):
        seen["retries"] = retries
        return ATOM

    monkeypatch.setattr(arxiv, "fetch_text", fake_fetch)
    arxiv.fetch_daily(
        Settings(arxiv_keywords="safety"), store=PaperStore(tmp_path / "s.json"), now=NOW
    )
    assert seen["retries"] >= 10  # 本网络到 arxiv 高频抖动,抓取需要足够的重试耐心
