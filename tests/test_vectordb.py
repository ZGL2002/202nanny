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
