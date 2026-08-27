import pytest

from nanny.errors import NannyError
from nanny.parser import parse
from tests.conftest import make_docx, make_pdf


def test_parse_pdf_pages(tmp_path):
    path = make_pdf(tmp_path, ["page one content", "page two content"])
    doc = parse(path)
    assert doc.source == "sample.pdf"
    assert len(doc.segments) == 2
    assert doc.segments[0].page == 1
    assert "page one" in doc.segments[0].text


def test_parse_docx_merges_paragraphs(tmp_path):
    paras = [f"paragraph-{i} " + "x" * 150 for i in range(10)]
    path = make_docx(tmp_path, paras)
    doc = parse(path, chunk_size=600)
    assert doc.source == "sample.docx"
    assert len(doc.segments) >= 2
    assert doc.segments[0].page == 1
    assert "paragraph-0" in doc.segments[0].text
    # 每段长度约 chunk_size
    assert all(len(s.text) >= 300 for s in doc.segments[:-1])


def test_unsupported_extension(tmp_path):
    f = tmp_path / "note.txt"
    f.write_text("hello", encoding="utf-8")
    with pytest.raises(NannyError) as e:
        parse(f)
    assert "PDF" in str(e.value)


def test_missing_file(tmp_path):
    with pytest.raises(NannyError):
        parse(tmp_path / "ghost.pdf")


def test_scanned_pdf_no_text(tmp_path):
    path = make_pdf(tmp_path, ["", ""])
    with pytest.raises(NannyError) as e:
        parse(path)
    assert "扫描件" in str(e.value)


def test_corrupt_pdf_raises_nanny(tmp_path):
    # pymupdf 对 "%PDF- garbage" 这类非法内容会抛 FileDataError(英文)
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF- garbage")
    with pytest.raises(NannyError) as e:
        parse(path)
    assert "损坏" in str(e.value)
    assert "broken.pdf" in str(e.value)
