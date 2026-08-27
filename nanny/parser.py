from pathlib import Path

import pymupdf
from docx import Document

from .errors import NannyError
from .models import ParsedDoc, Segment

SUPPORTED_EXTS = {".pdf", ".docx"}


def parse(path: str | Path, chunk_size: int = 600) -> ParsedDoc:
    p = Path(path)
    if not p.exists():
        raise NannyError(f"文件不存在:{p.name}")
    if p.suffix.lower() not in SUPPORTED_EXTS:
        raise NannyError(f"仅支持 PDF(.pdf)与 Word(.docx)文件,收到:{p.name}")
    segments = _parse_pdf(p) if p.suffix.lower() == ".pdf" else _parse_docx(p, chunk_size)
    if not any(s.text.strip() for s in segments):
        raise NannyError(f"未能从《{p.name}》提取到文本,疑似扫描件,暂不支持 OCR")
    return ParsedDoc(source=p.name, segments=segments)


def _parse_pdf(p: Path) -> list[Segment]:
    try:
        with pymupdf.open(str(p)) as doc:
            return [Segment(text=page.get_text(), page=i + 1) for i, page in enumerate(doc)]
    except Exception as e:  # 零字节/损坏的 PDF 会抛 pymupdf 原生英文异常,统一转中文
        raise NannyError(f"无法打开《{p.name}》,文件可能已损坏") from e


def _parse_docx(p: Path, chunk_size: int) -> list[Segment]:
    doc = Document(str(p))
    parts: list[str] = [para.text for para in doc.paragraphs]
    for table in doc.tables:  # 表格按行拼接,附在正文后
        for row in table.rows:
            cells = " ".join(c.text.strip() for c in row.cells if c.text.strip())
            if cells:
                parts.append(cells)
    segments: list[Segment] = []
    buf = ""
    for t in parts:
        buf = f"{buf}\n{t}" if buf else t
        if len(buf) >= chunk_size:
            segments.append(Segment(text=buf, page=len(segments) + 1))
            buf = ""
    if buf.strip():
        segments.append(Segment(text=buf, page=len(segments) + 1))
    return segments
