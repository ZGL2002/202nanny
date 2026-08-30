import shutil
from datetime import datetime
from pathlib import Path

from .chunker import chunk_segments
from .config import Settings
from .embeddings import EmbeddingClient
from .llm import ChatClient
from .models import Answer, IngestReport, SourceRef, pages_label
from .monitor import Monitor
from .parser import parse
from .vectordb import VectorDB

# 提示词第 3 条钉死的答复句式;query 据此判定"未找到"并隐藏来源,两处共用防止措辞漂移
NOT_FOUND_PHRASE = "现有论文库中没有找到相关内容"

SYSTEM_PROMPT = f"""你是实验室"202保姆"知识助手,基于检索到的毕业论文片段回答问题。
规则:
1. 只依据检索内容回答,不要编造;
2. 回答末尾不要罗列来源,系统会自动附加;
3. 检索内容不足以回答时,直接说明"{NOT_FOUND_PHRASE}";
4. 使用中文,条理清晰。"""


class RagPipeline:
    _ANSWER_CACHE_MAX = 256
    _QUESTION_CACHE_MAX = 512

    def __init__(
        self,
        settings: Settings,
        chat: ChatClient,
        embeddings: EmbeddingClient,
        db: VectorDB,
        monitor: Monitor | None = None,
    ):
        self.settings = settings
        self.chat = chat
        self.embeddings = embeddings
        self.db = db
        self._monitor = monitor
        self._gen = 0  # 索引代数:入库/删除各 +1,作为答案缓存的失效依据
        self._answer_cache: dict[tuple, Answer] = {}
        self._qcache: dict[str, list[float]] = {}

    def ingest(self, path: str | Path) -> IngestReport:
        p = Path(path)
        try:
            doc = parse(p, chunk_size=self.settings.chunk_size)
            uploads = Path(self.settings.data_dir) / "uploads"  # 原稿存档,便于换库重建
            uploads.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, uploads / p.name)
            chunks = chunk_segments(doc.segments, self.settings.chunk_size, self.settings.chunk_overlap)
            vectors = self.embeddings.embed_texts([c.text for c in chunks])
            updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.db.replace(doc.source, chunks, vectors, updated_at=updated_at)
            self._gen += 1
            report = IngestReport(
                source=doc.source, n_chunks=len(chunks), n_chars=sum(len(c.text) for c in chunks)
            )
        except Exception as e:
            if self._monitor:
                self._monitor.document_ingest_failed(p.name, str(e))
            raise
        if self._monitor:
            self._monitor.document_ingested(report.source, report.n_chunks, report.n_chars)
        return report

    def query(
        self,
        question: str,
        k: int | None = None,
        history: list[tuple[str, str]] | None = None,
    ) -> Answer:
        question = question.strip()  # 首尾空白不区分缓存,也避免污染提示词
        cache_key = (question, tuple(history or []), k, self._gen)
        if cache_key in self._answer_cache:
            return self._answer_cache[cache_key]
        ans = self._answer(question, k, history)
        self._answer_cache[cache_key] = ans
        if len(self._answer_cache) > self._ANSWER_CACHE_MAX:
            self._answer_cache.pop(next(iter(self._answer_cache)))  # 淘汰最旧
        return ans

    def delete(self, source: str) -> bool:
        """删除文档并失效答案缓存(UI 删除入口,勿绕过直接调 db)。"""
        ok = self.db.delete_by_source(source)
        if ok:
            self._gen += 1
            if self._monitor:
                self._monitor.document_deleted(source)
        return ok

    def _answer(
        self,
        question: str,
        k: int | None = None,
        history: list[tuple[str, str]] | None = None,
    ) -> Answer:
        if self.db.count() == 0:
            return Answer(text="知识库为空,请先在「文档库」页上传文档。", sources=[])
        if question in self._qcache:
            qvec = self._qcache[question]
        else:
            qvec = self.embeddings.embed_texts([question])[0]
            self._qcache[question] = qvec
            if len(self._qcache) > self._QUESTION_CACHE_MAX:
                self._qcache.pop(next(iter(self._qcache)))
        hits = self.db.query(qvec, k=k or self.settings.top_k)
        if not hits:
            return Answer(text="没有检索到相关内容。", sources=[])

        ctx = "\n\n".join(
            f"【片段{i + 1}】(出处:{h.source} {self._ref_label(h.source, h.pages)})\n{h.text}"
            for i, h in enumerate(hits)
        )
        dialogue = "".join(f"问:{q}\n答:{a}\n" for q, a in (history or [])[-3:])
        user = f"检索内容:\n{ctx}\n\n{dialogue}当前问题:{question}"
        text = self.chat.chat(SYSTEM_PROMPT, user)
        if NOT_FOUND_PHRASE in text:
            return Answer(text=text, sources=[])

        seen: set = set()
        sources: list[SourceRef] = []
        for h in hits:
            key = (h.source, tuple(h.pages))
            if key not in seen:
                seen.add(key)
                sources.append(
                    SourceRef(source=h.source, pages=list(h.pages), updated_at=h.updated_at)
                )
        return Answer(text=text, sources=sources)

    @staticmethod
    def _ref_label(source: str, pages: list[int]) -> str:
        unit = "段" if source.lower().endswith(".docx") else "页"
        return pages_label(pages, unit=unit)
