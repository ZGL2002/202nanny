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
