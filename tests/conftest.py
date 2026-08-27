import pymupdf
from docx import Document


def make_pdf(tmp_path, pages: list[str], name: str = "sample.pdf"):
    """用 PyMuPDF 生成含给定页文本的 PDF(ASCII 文本,避免字体依赖)。"""
    path = tmp_path / name
    with pymupdf.open() as doc:
        for text in pages:
            page = doc.new_page()
            page.insert_text((72, 72), text)
        doc.save(str(path))
    return path


def make_docx(tmp_path, paragraphs: list[str], name: str = "sample.docx"):
    path = tmp_path / name
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    doc.save(str(path))
    return path
