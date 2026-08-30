from types import SimpleNamespace

from nanny.config import Settings
from nanny.errors import NannyError
from nanny.models import Answer, SourceRef
from nanny.rag import RagPipeline, SYSTEM_PROMPT
from nanny.vectordb import VectorDB
from tests.conftest import make_pdf


DIM = 8


class FakeChat:
    def __init__(self, reply="生成的答案"):
        self.reply = reply
        self.calls = []

    def chat(self, system, user):
        self.calls.append({"system": system, "user": user})
        return self.reply


class FakeEmbeddings:
    def __init__(self):
        self.calls = []

    def embed_texts(self, texts):
        self.calls.append(list(texts))
        # 所有序列都返回同一向量:cosine 距离相同,检索结果顺序无关紧要
        return [[1.0] + [0.0] * (DIM - 1) for _ in texts]


def _pipeline(tmp_path, monitor=None):
    settings = Settings(data_dir=str(tmp_path / "data"))
    db = VectorDB(path=str(tmp_path / "chroma"), dim=DIM)
    chat = FakeChat()
    emb = FakeEmbeddings()
    return RagPipeline(settings, chat, emb, db, monitor=monitor), chat, emb, db


def test_ingest_report_and_archive(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pdf = make_pdf(tmp_path, ["alpha beta gamma " * 40, "second page text " * 40])
    report = pipe.ingest(pdf)
    assert report.source == "sample.pdf"
    assert report.n_chunks >= 1
    assert report.n_chars > 0
    assert db.count() == report.n_chunks
    assert (tmp_path / "data" / "uploads" / "sample.pdf").exists()


def test_reingest_no_duplicates(tmp_path):
    pipe, *_ = _pipeline(tmp_path)
    pdf = make_pdf(tmp_path, ["alpha beta gamma " * 40])
    r1 = pipe.ingest(pdf)
    r2 = pipe.ingest(pdf)
    assert r1.n_chunks == r2.n_chunks
    sources = {s["source"]: s["n_chunks"] for s in pipe.db.list_sources()}
    assert sources["sample.pdf"] == r2.n_chunks


def test_query_builds_prompt_with_context(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pdf = make_pdf(tmp_path, ["alpha beta gamma " * 40])
    pipe.ingest(pdf)
    ans = pipe.query("论文讲了什么?", history=[("上一问", "上一答")])
    assert isinstance(ans, Answer)
    assert ans.text == "生成的答案"
    assert len(chat.calls) == 1
    call = chat.calls[0]
    assert call["system"] == SYSTEM_PROMPT
    assert "alpha beta gamma" in call["user"]
    assert "出处" in call["user"]
    assert "上一问" in call["user"]  # 历史进入提示词
    assert "论文讲了什么?" in call["user"]
    assert ans.sources and all(isinstance(s, SourceRef) for s in ans.sources)


def test_query_dedups_sources(tmp_path):
    pipe, *_ = _pipeline(tmp_path)
    pdf = make_pdf(tmp_path, ["alpha " * 100, "beta " * 100])
    pipe.ingest(pdf)
    ans = pipe.query("问题", k=5)
    assert [s.source for s in ans.sources] == ["sample.pdf"]


def test_query_empty_db(tmp_path):
    pipe, chat, *_ = _pipeline(tmp_path)
    ans = pipe.query("任何问题")
    assert "知识库为空" in ans.text
    assert ans.sources == []
    assert chat.calls == []  # 未调用 LLM


def test_sources_carry_ingest_version(tmp_path):
    pipe, *_ = _pipeline(tmp_path)
    pdf = make_pdf(tmp_path, ["alpha " * 100])
    pipe.ingest(pdf)
    ans = pipe.query("问题")
    assert ans.sources and ans.sources[0].updated_at  # 非空版本时间
    assert len(ans.sources[0].updated_at) == 16  # "YYYY-MM-DD HH:MM" 形态


def test_query_caches_answer_and_question_embedding(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    a1 = pipe.query("同一个问题")
    a2 = pipe.query("同一个问题")
    assert a2.text == a1.text
    assert len(chat.calls) == 1  # 答案缓存:LLM 只调一次
    assert len(emb.calls) == 2  # 入库 1 次 + 问题向量化 1 次,第二次查询命中缓存


def test_cache_normalizes_whitespace(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    pipe.query("  论文讲了什么?  ")
    pipe.query("论文讲了什么?")
    assert len(chat.calls) == 1  # 首尾空白差异不算新问题
    assert len(emb.calls) == 2  # 问题向量也被复用(入库 1 + 提问 1)


def test_ingest_invalidates_answer_cache(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    pipe.query("同一个问题")
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100, "beta " * 100]))
    pipe.query("同一个问题")
    assert len(chat.calls) == 2  # 入库后缓存失效,重新生成


def test_delete_invalidates_cache_and_drops_source(tmp_path):
    pipe, chat, emb, db = _pipeline(tmp_path)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100], name="A.pdf"))
    pipe.ingest(make_pdf(tmp_path, ["beta " * 100], name="B.pdf"))
    ans = pipe.query("问题")
    assert {s.source for s in ans.sources} == {"A.pdf", "B.pdf"}
    assert pipe.delete("B.pdf") is True
    ans2 = pipe.query("问题")  # 若缓存未失效,答案仍会引用 B.pdf
    assert {s.source for s in ans2.sources} == {"A.pdf"}
    assert len(chat.calls) == 2
    assert pipe.delete("B.pdf") is False


def test_no_found_answer_carries_no_sources(tmp_path):
    # 检索有命中但不相关:LLM 按提示词第 3 条回复"没有找到"时,不应再附检索出处
    settings = Settings(data_dir=str(tmp_path / "data"))
    db = VectorDB(path=str(tmp_path / "chroma"), dim=DIM)
    chat = FakeChat(reply="现有论文库中没有找到相关内容。")
    emb = FakeEmbeddings()
    pipe = RagPipeline(settings, chat, emb, db)
    pdf = make_pdf(tmp_path, ["alpha " * 100])
    pipe.ingest(pdf)
    ans = pipe.query("一个完全不相关的问题")
    assert "没有找到相关内容" in ans.text
    assert ans.sources == []


class FakeMonitor:
    def __init__(self):
        self.ingested = []
        self.ingest_failed = []
        self.deleted = []

    def document_ingested(self, source, n_chunks, n_chars):
        self.ingested.append((source, n_chunks, n_chars))

    def document_ingest_failed(self, source, error):
        self.ingest_failed.append((source, error))

    def document_deleted(self, source):
        self.deleted.append(source)


def test_ingest_notifies_monitor(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    report = pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    assert m.ingested == [(report.source, report.n_chunks, report.n_chars)]
    assert m.ingest_failed == []


def test_ingest_failure_notifies_and_reraises(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"not a pdf")
    try:
        pipe.ingest(bad)
        assert False, "应当抛出解析异常"
    except Exception:
        pass
    assert m.ingest_failed and m.ingest_failed[0][0] == "broken.pdf"
    assert m.ingested == []


def test_delete_notifies_monitor(tmp_path):
    m = FakeMonitor()
    pipe, *_ = _pipeline(tmp_path, monitor=m)
    pipe.ingest(make_pdf(tmp_path, ["alpha " * 100]))
    assert pipe.delete("sample.pdf") is True
    assert m.deleted == ["sample.pdf"]
