import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import Settings
from .errors import NannyError
from .feishu import FeishuClient
from .llm import ChatClient
from .monitor import Monitor
from .webfetch import fetch_text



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


def parse_arxiv_rss(xml_text: str, published: datetime) -> list[Paper]:
    """解析 arXiv 官方 RSS(每日一期)。description 为 "arXiv:xxx Announce Type: ...\\nAbstract: 正文",
    无发布时间戳,统一用抓取时刻(published 参数)。"""
    root = ET.fromstring(xml_text)
    papers: list[Paper] = []
    for item in root.iter("item"):
        title = re.sub(r"\s+", " ", html.unescape(item.findtext("title") or "")).strip()
        url = (item.findtext("link") or "").strip()
        raw = re.sub(r"\s+", " ", html.unescape(item.findtext("description") or ""))
        abstract = raw.split("Abstract:", 1)[1].strip() if "Abstract:" in raw else raw
        if title and url:
            papers.append(Paper(title=title, url=url, abstract=abstract, published=published))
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


_BATCH = 5
_RSS = "https://rss.arxiv.org/rss"
# 本网络到 arxiv 连通性高频抖动(实测单次成功率低),10 次重试约 2 分钟,组合成功率 >90%
_FETCH_RETRIES = 10


def _summarize_batch(chat: ChatClient, batch: list[Paper]) -> list[str | None]:
    prompt = "\n".join(
        f"{i + 1}. {p.title}\n   摘要:{p.abstract[:600]}" for i, p in enumerate(batch)
    )
    text = chat.chat(
        "你是论文摘要助手。对下面每篇论文各输出一行:编号. 一句中文摘要(不超过 40 字,说清它做了什么)。"
        "只输出这些行,不要任何其他内容。",
        prompt,
    )
    result: list[str | None] = [None] * len(batch)
    for line in text.strip().splitlines():
        m = re.match(r"^(\d+)[.、:]\s*(.+)$", line.strip())
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(batch):
                result[idx] = m.group(2)[:60]
    return result


def summarize(papers: list[Paper], chat: ChatClient) -> tuple[list[str | None], str | None]:
    """逐篇一句中文摘要(每 5 篇一次调用)+ 全部标题→本周综述;任何失败降级为 None,不抛出。"""
    abstracts: list[str | None] = [None] * len(papers)
    for i in range(0, len(papers), _BATCH):
        try:
            abstracts[i : i + _BATCH] = _summarize_batch(chat, papers[i : i + _BATCH])
        except Exception:
            continue
    overview: str | None = None
    try:
        titles = "\n".join(f"{i + 1}. {p.title}" for i, p in enumerate(papers))
        overview = chat.chat(
            "你是论文周报助手。根据论文标题归纳本周 AI 安全研究的 3-5 句中文趋势综述,"
            "不要罗列标题,直接输出综述正文。",
            titles,
        ).strip() or None
    except Exception:
        pass
    return abstracts, overview


def fetch_daily(
    settings: Settings,
    store: PaperStore | None = None,
    monitor: Monitor | None = None,
    now: datetime | None = None,
) -> int:
    """每日增量抓取(arXiv 官方 RSS,每类别一档,类别间 3 秒礼貌间隔):
    本地关键词过滤后按 URL 去重累积;RSS 每日一期,停机多天只覆盖最近一期。"""
    now = now or datetime.now()
    store = store or PaperStore(Path(settings.data_dir) / "arxiv_store.json")
    days = store.days_since_fetch(now)
    if days is not None and days > 1 and monitor:
        monitor.note(f"距上次论文抓取 {days:.0f} 天,RSS 每日一期,中间档期无法回补")
    cats = [c.strip() for c in settings.arxiv_categories.split(",") if c.strip()]
    papers: list[Paper] = []
    for i, cat in enumerate(cats):
        if i:
            time.sleep(3)
        papers.extend(parse_arxiv_rss(fetch_text(f"{_RSS}/{cat}", retries=_FETCH_RETRIES), now))
    return store.add(
        filter_papers(papers, settings.arxiv_keywords.split(","), now - timedelta(days=2), now),
        now=now,
    )


def run_arxiv_digest(
    settings: Settings,
    chat: ChatClient,
    feishu: FeishuClient,
    monitor: Monitor | None = None,
    store: PaperStore | None = None,
) -> None:
    """周二发送:取累积最新 N 篇 → LLM 摘要 → 分卡推送 → 清空存储;全部卡片失败则回填,下周重试。"""
    store = store or PaperStore(Path(settings.data_dir) / "arxiv_store.json")
    papers = store.take(settings.arxiv_max_papers)
    today = datetime.now()
    if not papers:
        ok = feishu.send("info", "📚 AI 安全论文周报", ["本期未检索到相关论文,下周二见。"])
        if not ok and monitor:
            monitor.note("论文周报推送失败(本期无论文)")
        return
    abstracts, overview = summarize(papers, chat)
    range_label = f"{(today - timedelta(days=6)).strftime('%m-%d')}–{today.strftime('%m-%d')}"
    head = overview or "本期综述生成失败,可直接浏览下方论文列表。"
    results: list[bool] = [
        feishu.send("info", f"📚 AI 安全论文周报({range_label},共 {len(papers)} 篇)",
                    [head, "按提交时间倒序,标题可点击查看原文。"])
    ]
    for i in range(0, len(papers), _BATCH):
        chunk = papers[i : i + _BATCH]
        lines: list[str] = []
        for j, p in enumerate(chunk):
            idx = i + j + 1
            lines.append(f"**{idx}. [{p.title}]({p.url})**")
            if abstracts[idx - 1]:
                lines.append(abstracts[idx - 1])  # type: ignore[index]
        results.append(
            feishu.send("info", f"📚 论文列表({i // _BATCH + 1}/{(len(papers) + _BATCH - 1) // _BATCH})", lines)
        )
    if not any(results):
        store.add(papers, now=datetime.now())  # 全部卡片失败:回填本周论文,下周二重试
        if monitor:
            monitor.note(f"论文周报推送全部失败({len(papers)} 篇已回填,下周二重试)")
        return
    if monitor:
        monitor.note(f"论文周报已发送:{sum(results)}/{len(results)} 张卡片成功,共 {len(papers)} 篇")


if __name__ == "__main__":
    s = Settings.load()
    if not s.arxiv_webhook_url:
        raise SystemExit("未配置 ARXIV_WEBHOOK_URL,请参考 .env.example")
    _monitor = Monitor(None, log_dir=s.log_dir)
    _chat = ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model)
    _feishu = FeishuClient(s.arxiv_webhook_url, s.arxiv_secret)
    _store = PaperStore(Path(s.data_dir) / "arxiv_store.json")
    _n = fetch_daily(s, store=_store, monitor=_monitor)
    _monitor.note(f"手动抓取新增 {_n} 篇")
    run_arxiv_digest(s, _chat, _feishu, monitor=_monitor, store=_store)
