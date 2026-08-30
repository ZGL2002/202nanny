import pytest

from nanny.models import Chunk
from nanny.vectordb import VectorDB

E1 = [1.0, 0.0, 0.0, 0.0]
E2 = [0.0, 1.0, 0.0, 0.0]


def _chunks(*pages):
    return [Chunk(text=f"内容{p}", pages=[p], index=i) for i, p in enumerate(pages)]


def test_add_query_roundtrip(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.add("论文A.pdf", _chunks(1, 2), [E1, E2])
    hits = db.query([0.99, 0.01, 0.0, 0.0], k=2)
    assert len(hits) == 2
    assert hits[0].source == "论文A.pdf"
    assert hits[0].text == "内容1"  # 与查询向量更近
    assert hits[0].pages == [1]


def test_query_empty_db(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    assert db.query(E1) == []


def test_delete_and_list(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.add("A.pdf", _chunks(1, 2), [E1, E2])
    db.add("B.pdf", _chunks(1), [E1])
    assert [s["source"] for s in db.list_sources()] == ["A.pdf", "B.pdf"]
    assert db.list_sources()[0]["n_chunks"] == 2
    assert db.delete_by_source("A.pdf") is True
    assert db.count() == 1
    assert db.delete_by_source("A.pdf") is False
    hits = db.query(E1, k=10)
    assert {h.source for h in hits} == {"B.pdf"}


def test_add_mismatch_raises(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    with pytest.raises(ValueError):
        db.add("A.pdf", _chunks(1, 2), [E1])  # chunks 2 个,向量 1 个


def test_dim_mismatch_raises(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    with pytest.raises(ValueError):
        db.add("A.pdf", _chunks(1), [[1.0, 0.0]])


def test_replace_swaps_content_and_shrinks_tail(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.add("论文A.pdf", _chunks(1, 2, 3), [E1, E2, E1])
    assert db.count() == 3
    db.replace("论文A.pdf", [Chunk(text="新内容", pages=[1], index=0)], [E2])
    assert db.count() == 1  # 旧块(含缩容残留)全部消失
    assert [h.text for h in db.query(E2, k=10)] == ["新内容"]
    assert db.list_sources() == [{"source": "论文A.pdf", "n_chunks": 1}]


def test_replace_grows_chunk_count(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.add("A.pdf", _chunks(1), [E1])
    db.replace("A.pdf", _chunks(1, 2), [E1, E2])
    assert db.count() == 2


def test_replace_leaves_other_sources_intact(tmp_path):
    # B.pdf 的块索引 9 大于 A 新版块数,若清残留时漏了 source 过滤会误删 B
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.add("A.pdf", _chunks(1, 2), [E1, E2])
    db.add("B.pdf", [Chunk(text="B内容", pages=[9], index=9)], [E2])
    db.replace("A.pdf", [Chunk(text="新A", pages=[1], index=0)], [E1])
    assert db.count() == 2  # A 新 1 块 + B 1 块
    hits = db.query(E2, k=10)
    assert hits[0].source == "B.pdf" and hits[0].text == "B内容"  # B 完好且最相关
    assert hits[1].text == "新A"  # A 已是新内容


def test_replace_validates_mismatch(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    with pytest.raises(ValueError):
        db.replace("A.pdf", _chunks(1, 2), [E1])  # 数量不一致
    with pytest.raises(ValueError):
        db.replace("A.pdf", _chunks(1), [[1.0, 0.0]])  # 维度不一致


def test_updated_at_stored_and_returned(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.replace("A.pdf", _chunks(1), [E1], updated_at="2026-08-30 14:32")
    hits = db.query(E1, k=5)
    assert hits[0].updated_at == "2026-08-30 14:32"


def test_replace_updates_version(tmp_path):
    db = VectorDB(path=str(tmp_path / "chroma"), dim=4)
    db.replace("A.pdf", _chunks(1), [E1], updated_at="2026-08-01 09:00")
    db.replace("A.pdf", _chunks(1), [E2], updated_at="2026-08-30 14:32")
    assert db.query(E2, k=5)[0].updated_at == "2026-08-30 14:32"
