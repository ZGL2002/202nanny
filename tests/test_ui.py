import gradio as gr

from nanny.models import Answer, SourceRef
from nanny.ui import build_app, format_answer
from tests.test_rag import _pipeline


def test_format_answer_with_sources():
    ans = Answer(
        text="论文使用了对比学习。",
        sources=[SourceRef(source="张三论文.pdf", pages=[3, 4]), SourceRef(source="李四论文.docx", pages=[2])],
    )
    out = format_answer(ans)
    assert out.startswith("论文使用了对比学习。")
    assert "张三论文.pdf" in out and "3-4页" in out
    assert "李四论文.docx" in out and "2段" in out


def test_format_answer_without_sources():
    assert format_answer(Answer(text="知识库为空", sources=[])) == "知识库为空"


def test_format_answer_renders_version_stamp():
    ans = Answer(
        text="论文使用了对比学习。",
        sources=[SourceRef(source="张三论文.pdf", pages=[3], updated_at="2026-08-30 14:32")],
    )
    out = format_answer(ans)
    assert "(2026-08-30 14:32版本)" in out


def test_build_app_returns_blocks(tmp_path):
    pipe, *_ = _pipeline(tmp_path)
    app = build_app(pipe)
    assert isinstance(app, gr.Blocks)
