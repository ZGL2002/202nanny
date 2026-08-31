import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


@dataclass
class Paper:
    title: str
    url: str
    abstract: str
    published: datetime

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "abstract": self.abstract,
            "published": self.published.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Paper":
        return cls(
            title=d["title"],
            url=d["url"],
            abstract=d["abstract"],
            published=datetime.fromisoformat(d["published"]),
        )


class PaperStore:
    """累积论文持久化;原子写,损坏文件按空存储处理(丢一期累积好过卡死)。"""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._papers: list[Paper] = []
        self._last_fetch: datetime | None = None
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                self._papers = [Paper.from_dict(p) for p in raw.get("papers", [])]
                if raw.get("last_fetch"):
                    self._last_fetch = datetime.fromisoformat(raw["last_fetch"])
            except Exception:
                self._papers, self._last_fetch = [], None

    def add(self, papers: list[Paper], now: datetime | None = None) -> int:
        """按 URL 去重追加,返回实际新增数。"""
        known = {p.url for p in self._papers}
        fresh = [p for p in papers if p.url not in known]
        self._papers.extend(fresh)
        self._last_fetch = now or datetime.now()
        self._save()
        return len(fresh)

    def take(self, max_n: int) -> list[Paper]:
        """按提交时间倒序取前 N 篇,并清空全部存储(发送语义)。"""
        chosen = sorted(self._papers, key=lambda p: p.published, reverse=True)[: max(0, max_n)]
        self._papers = []
        self._save()
        return chosen

    def days_since_fetch(self, now: datetime) -> float | None:
        if self._last_fetch is None:
            return None
        return (now - self._last_fetch).total_seconds() / 86400

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "papers": [p.to_dict() for p in self._papers],
            "last_fetch": self._last_fetch.isoformat() if self._last_fetch else None,
        }
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)


def build_query(categories: list[str], keywords: list[str], since: datetime, until: datetime) -> str:
    """arxiv API 查询:类别 OR + 关键词 OR + 提交时间窗(关键词进 API 预筛,避免全量拉取)。"""
    cats = " OR ".join(f"cat:{c.strip()}" for c in categories if c.strip())
    kws = " OR ".join(f'all:"{k.strip()}"' for k in keywords if k.strip())
    fmt = "%Y%m%d%H%M"
    return f"({cats}) AND ({kws}) AND submittedDate:[{since.strftime(fmt)} TO {until.strftime(fmt)}]"


def parse_atom(xml_text: str) -> list[Paper]:
    root = ET.fromstring(xml_text)
    papers: list[Paper] = []
    for entry in root.findall("a:entry", _ATOM_NS):
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", _ATOM_NS)).strip()
        abstract = re.sub(r"\s+", " ", entry.findtext("a:summary", "", _ATOM_NS)).strip()
        url = ""
        for link in entry.findall("a:link", _ATOM_NS):
            href = link.get("href", "")
            if link.get("type") == "application/pdf" and href:
                continue  # 优先可读的 abs 页
            if href and (link.get("rel") in (None, "alternate")):
                url = href
                break
        if not url:  # 没有 alternate 时退而求其次用 pdf 链接
            for link in entry.findall("a:link", _ATOM_NS):
                if link.get("href"):
                    url = link.get("href", "")
                    break
        published = entry.findtext("a:published", "", _ATOM_NS)
        try:
            dt = datetime.fromisoformat(published.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            dt = datetime.min
        if title and url:
            papers.append(Paper(title=title, url=url, abstract=abstract, published=dt))
    return papers


def filter_papers(
    papers: list[Paper],
    keywords: list[str],
    since: datetime,
    until: datetime,
    max_papers: int | None = None,
) -> list[Paper]:
    """本地复核:时间窗内且标题+摘要小写含任一关键词(API 的 all: 会匹配作者等元数据)。"""
    kws = [k.strip().lower() for k in keywords if k.strip()]

    def hit(p: Paper) -> bool:
        text = f"{p.title} {p.abstract}".lower()
        return any(k in text for k in kws)

    out = [p for p in papers if since <= p.published <= until and hit(p)]
    out.sort(key=lambda p: p.published, reverse=True)
    return out[:max_papers] if max_papers else out
