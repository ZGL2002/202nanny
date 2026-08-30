from dataclasses import dataclass


@dataclass
class Segment:
    """文档提取出的带页码(PDF)或段号(docx)的文本段。"""

    text: str
    page: int


@dataclass
class Chunk:
    """切分后的文本块,pages 为覆盖的页码/段号。"""

    text: str
    pages: list[int]
    index: int


@dataclass
class ParsedDoc:
    """一份文档的解析结果,source 为文件名。"""

    source: str
    segments: list[Segment]


@dataclass
class Hit:
    """一次检索命中。"""

    text: str
    source: str
    pages: list[int]
    distance: float
    updated_at: str = ""  # 该来源最近一次入库时间,用于展示版本


def pages_label(pages: list[int], unit: str = "页") -> str:
    """把页码列表压缩成展示用标签,如 [3,4] -> '3-4'。"""
    if not pages:
        return "?"
    if len(pages) == 1:
        return f"{pages[0]}{unit}"
    return f"{pages[0]}-{pages[-1]}{unit}"


@dataclass
class IngestReport:
    """一次入库的结果。"""

    source: str
    n_chunks: int
    n_chars: int


@dataclass
class SourceRef:
    """回答引用来源。"""

    source: str
    pages: list[int]
    updated_at: str = ""  # 引用版本的入库时间,UI 渲染为"(…版本)"


@dataclass
class Answer:
    """一次问答的结果。"""

    text: str
    sources: list[SourceRef]
