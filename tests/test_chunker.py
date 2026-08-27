import pytest

from nanny.chunker import chunk_segments
from nanny.models import Segment


def test_empty_and_blank():
    assert chunk_segments([]) == []
    assert chunk_segments([Segment(text="  \n ", page=1)]) == []


def test_single_short_segment():
    segs = [Segment(text="这是一段短文本。", page=1)]
    chunks = chunk_segments(segs, chunk_size=600, overlap=100)
    assert len(chunks) == 1
    assert chunks[0].text == "这是一段短文本。"
    assert chunks[0].pages == [1]
    assert chunks[0].index == 0


def test_pages_tracked_across_segments():
    segs = [
        Segment(text="甲" * 400, page=1),
        Segment(text="乙" * 100, page=2),
        Segment(text="丙" * 400, page=3),
    ]
    chunks = chunk_segments(segs, chunk_size=600, overlap=100)
    assert len(chunks) == 2
    assert chunks[0].pages == [1, 2]  # 甲+乙 合并进第一块
    assert chunks[1].pages == [3]     # 重叠尾不计入页码(设计:pages 只记新增单元)


def test_size_limit_and_overlap_invariant():
    text = "。" * 0  # 占位,下面构造无句读长文本
    text = "字" * 5000
    segs = [Segment(text=text, page=1)]
    chunks = chunk_segments(segs, chunk_size=600, overlap=100)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c.text) <= 600 + 100
    for prev, nxt in zip(chunks, chunks[1:]):
        tail = prev.text[-100:]
        assert nxt.text.startswith(tail)


def test_sentence_boundary_preferred():
    # 段落由完整句子组成,切分点应落在句末而不是句子中间
    text = "。".join(f"第{i}句话内容" for i in range(1, 200)) + "。"
    segs = [Segment(text=text, page=1)]
    chunks = chunk_segments(segs, chunk_size=600, overlap=100)
    for prev, nxt in zip(chunks, chunks[1:]):
        body = nxt.text[100:]  # 去掉重叠尾后应从句子边界开始
        assert body.startswith("第")


def test_multi_unit_chunk_respects_size_limit():
    # 多个短单元拼进同一块时,拼接分隔符也计入长度预算
    text = "\n\n".join("字" * 100 for _ in range(20))
    segs = [Segment(text=text, page=1)]
    chunks = chunk_segments(segs, chunk_size=600, overlap=100)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c.text) <= 600 + 100


def test_invalid_overlap():
    with pytest.raises(ValueError):
        chunk_segments([Segment(text="x", page=1)], chunk_size=100, overlap=100)
