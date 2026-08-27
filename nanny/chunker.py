import re

from .models import Chunk, Segment

# 在句末标点(中英文)之后切分,保留标点
_SENTENCE_SPLIT = re.compile(r"(?<=[。!?;!?])")


def _split_units(text: str, limit: int) -> list[str]:
    """把文本拆成不超过 limit 的拼接单元:段落 → 句子 → 硬切。"""
    units: list[str] = []
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if len(para) <= limit:
            units.append(para)
            continue
        buf = ""
        for sent in _SENTENCE_SPLIT.split(para):
            if len(sent) > limit:  # 超长句子硬切
                if buf:
                    units.append(buf)
                    buf = ""
                while len(sent) > limit:
                    units.append(sent[:limit])
                    sent = sent[limit:]
                buf = sent
                continue
            if buf and len(buf) + len(sent) > limit:
                units.append(buf)
                buf = sent
            else:
                buf += sent
        if buf:
            units.append(buf)
    return units


def chunk_segments(
    segments: list[Segment], chunk_size: int = 600, overlap: int = 100
) -> list[Chunk]:
    if overlap >= chunk_size:
        raise ValueError(f"切分参数非法:overlap({overlap}) 必须小于 chunk_size({chunk_size})")

    units: list[tuple[str, int]] = []
    for seg in segments:
        if not seg.text or not seg.text.strip():
            continue
        for u in _split_units(seg.text, chunk_size):
            units.append((u, seg.page))
    if not units:
        return []

    chunks: list[Chunk] = []
    carry = ""  # 上一块尾部,作为下一块开头(重叠)
    cur: list[str] = []
    cur_len = 0
    cur_pages: set[int] = set()

    def close() -> None:
        nonlocal carry, cur, cur_len, cur_pages
        body = "\n".join(cur)
        text = carry + body if carry else body
        chunks.append(Chunk(text=text.strip(), pages=sorted(cur_pages), index=len(chunks)))
        tail = text[-overlap:]
        carry = tail if len(text) > overlap else text
        cur, cur_len, cur_pages = [], 0, set()

    for unit, page in units:
        # len(cur) = 拼接分隔符个数,预算须计入,否则块长可超 chunk_size+overlap
        if cur and cur_len + len(cur) + len(unit) > chunk_size:
            close()
            cur_pages.add(page)  # close 清空后重新登记本页
        else:
            cur_pages.add(page)
        cur.append(unit)
        cur_len += len(unit)
    if cur:
        close()
    return chunks
