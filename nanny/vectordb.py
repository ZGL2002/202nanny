from pathlib import Path

import chromadb

from .models import Chunk, Hit

COLLECTION = "nanny_docs"


class VectorDB:
    """Chroma 持久化向量库封装。接口与后端解耦,后续可替换为 Milvus 实现。"""

    def __init__(self, path: str, dim: int):
        self.dim = dim
        self._col = chromadb.PersistentClient(path=str(Path(path))).get_or_create_collection(
            name=COLLECTION, metadata={"hnsw:space": "cosine"}
        )

    def add(
        self, source: str, chunks: list[Chunk], vectors: list[list[float]], updated_at: str = ""
    ) -> None:
        self._validate(source, chunks, vectors)
        if not chunks:
            return
        self._col.add(
            ids=self._ids(source, chunks),
            documents=[c.text for c in chunks],
            embeddings=vectors,
            metadatas=self._metadatas(source, chunks, updated_at),
        )

    def replace(
        self, source: str, chunks: list[Chunk], vectors: list[list[float]], updated_at: str = ""
    ) -> None:
        """用 upsert 整体替换同源旧块:先覆写再清残留,消除 delete→add 之间的检索空窗。"""
        self._validate(source, chunks, vectors)
        if not chunks:
            self.delete_by_source(source)
            return
        self._col.upsert(
            ids=self._ids(source, chunks),
            documents=[c.text for c in chunks],
            embeddings=vectors,
            metadatas=self._metadatas(source, chunks, updated_at),
        )
        # 块数变少时清掉新版之外的残留旧块(索引连续,删 >= 新块数的尾部即可)
        self._col.delete(
            where={"$and": [{"source": source}, {"chunk_index": {"$gte": len(chunks)}}]}
        )

    def _validate(self, source: str, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError(f"chunks({len(chunks)}) 与 vectors({len(vectors)}) 数量不一致")
        for v in vectors:
            if len(v) != self.dim:
                raise ValueError(f"向量维度 {len(v)} 与库配置 {self.dim} 不一致")

    @staticmethod
    def _ids(source: str, chunks: list[Chunk]) -> list[str]:
        return [f"{source}:{c.index}" for c in chunks]

    @staticmethod
    def _metadatas(source: str, chunks: list[Chunk], updated_at: str = "") -> list[dict]:
        return [
            {
                "source": source,
                "pages": ",".join(str(p) for p in c.pages),
                "chunk_index": c.index,
                "updated_at": updated_at,
            }
            for c in chunks
        ]

    def query(self, vector: list[float], k: int = 5, where: dict | None = None) -> list[Hit]:
        if self._col.count() == 0:
            return []
        n = min(k, self._col.count())
        res = self._col.query(query_embeddings=[vector], n_results=n, where=where)
        hits: list[Hit] = []
        for i in range(len(res["ids"][0])):
            meta = res["metadatas"][0][i]
            pages = [int(x) for x in str(meta.get("pages", "")).split(",") if x]
            hits.append(
                Hit(
                    text=res["documents"][0][i],
                    source=meta["source"],
                    pages=pages,
                    distance=res["distances"][0][i],
                    updated_at=str(meta.get("updated_at", "") or ""),
                )
            )
        return hits

    def delete_by_source(self, source: str) -> bool:
        got = self._col.get(where={"source": source})
        if not got["ids"]:
            return False
        self._col.delete(where={"source": source})
        return True

    def list_sources(self) -> list[dict]:
        metas = self._col.get(include=["metadatas"])["metadatas"] or []
        counter: dict[str, int] = {}
        for m in metas:
            counter[m["source"]] = counter.get(m["source"], 0) + 1
        return [{"source": s, "n_chunks": n} for s, n in sorted(counter.items())]

    def count(self) -> int:
        return self._col.count()
