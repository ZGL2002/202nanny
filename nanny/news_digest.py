import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .config import Settings
from .errors import NannyError
from .feishu import FeishuClient
from .llm import ChatClient
from .monitor import Monitor
from .webfetch import fetch_text

_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass
class NewsItem:
    title: str
    url: str
    source: str
    score: int = 0


def parse_feed(xml_text: str, source: str) -> list[NewsItem]:
    """RSS 2.0(channel/item)与 Atom(feed/entry)通吃,只取 title 与 link。"""
    root = ET.fromstring(xml_text)
    out: list[NewsItem] = []
    if root.tag == _ATOM + "feed":
        for entry in root.findall(_ATOM + "entry"):
            title = (entry.findtext(_ATOM + "title") or "").strip()
            url = ""
            for link in entry.findall(_ATOM + "link"):
                href = link.get("href", "")
                if href and link.get("rel") in (None, "alternate"):
                    url = href
                    break
            if title and url:
                out.append(NewsItem(title=title, url=url, source=source))
    else:
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title and link:
                out.append(NewsItem(title=title, url=link, source=source))
    return out


def parse_hn(json_text: str) -> list[NewsItem]:
    data = json.loads(json_text)
    out: list[NewsItem] = []
    for hit in data.get("hits", []):
        title = (hit.get("title") or "").strip()
        if not title:
            continue
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
        out.append(NewsItem(title=title, url=url, source="Hacker News", score=int(hit.get("points") or 0)))
    out.sort(key=lambda i: i.score, reverse=True)  # 按热度降序,轮转混排的源内顺序
    return out


def normalize_url(url: str) -> str:
    """URL 归一(去协议差异/query/fragment/尾斜杠),仅用于去重判定。"""
    u = url.strip()
    if u.startswith("https://"):
        u = "http://" + u[len("https://"):]
    u = u.split("#", 1)[0].split("?", 1)[0]
    return u.rstrip("/")


def mix_news(items_by_source: dict[str, list[NewsItem]], total: int) -> list[NewsItem]:
    """URL 去重后各源轮转各取一条,直到凑满 total(国内外来源均衡)。"""
    queues = [list(items) for items in items_by_source.values() if items]
    seen: set[str] = set()
    out: list[NewsItem] = []
    while queues and len(out) < total:
        progressed = False
        for q in list(queues):
            if len(out) >= total:
                break  # 轮转一轮可能超出 total,凑满即停
            while q:
                item = q.pop(0)
                key = normalize_url(item.url)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
                    progressed = True
                    break
            if not q:
                queues.remove(q)
        if not progressed:
            break  # 全部源都已耗尽
    return out


_SOURCES: dict[str, Callable[[], list[NewsItem]]] = {}


def register(name: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        _SOURCES[name] = fn
        return fn

    return deco


@register("hn")
def _fetch_hn() -> list[NewsItem]:
    return parse_hn(fetch_text("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30"))


@register("solidot")
def _fetch_solidot() -> list[NewsItem]:
    return parse_feed(fetch_text("https://www.solidot.org/index.rss"), "Solidot")


@register("verge")
def _fetch_verge() -> list[NewsItem]:
    return parse_feed(fetch_text("https://www.theverge.com/rss/index.xml"), "The Verge")


@register("techcrunch")
def _fetch_techcrunch() -> list[NewsItem]:
    return parse_feed(fetch_text("https://techcrunch.com/feed/"), "TechCrunch")


def known_sources() -> list[str]:
    return sorted(_SOURCES)


def run_news_digest(
    settings: Settings,
    chat: ChatClient,
    feishu: FeishuClient,
    monitor: Monitor | None = None,
) -> None:
    """每日执行:抓取启用源 → 去重混排取 N 条 → LLM 综述 → 单卡推送。"""
    by_source: dict[str, list[NewsItem]] = {}
    for name in (s.strip() for s in settings.news_sources.split(",")):
        if not name:
            continue
        fn = _SOURCES.get(name)
        if fn is None:
            raise NannyError(f"未知新闻源:{name}(可选:{'、'.join(known_sources())})")
        try:
            by_source[name] = fn()
        except Exception as e:  # 单源失败跳过,不拖垮整期
            if monitor:
                monitor.note(f"新闻源 {name} 抓取失败(已跳过):{e}")
    if not by_source:
        if monitor:
            monitor.note("全部新闻源抓取失败,本期科技日报跳过")
        return
    items = mix_news(by_source, settings.news_max_items)
    overview: str | None = None
    try:
        titles = "\n".join(f"- [{it.source}] {it.title}" for it in items)
        overview = chat.chat(
            "你是科技新闻编辑。根据今天的新闻标题,用中文归纳 3-5 句今日热点(按主题组织,提到具体事件),"
            "直接输出归纳正文。",
            titles,
        ).strip() or None
    except Exception:
        pass
    lines = ([overview] if overview else []) + [f"[{it.title}]({it.url})|{it.source}" for it in items]
    ok = feishu.send("info", f"📰 科技日报 {datetime.now().strftime('%Y-%m-%d')}", lines)
    if not ok:
        if monitor:
            monitor.note(f"科技日报推送失败({len(items)} 条已跳过)")
        return
    if monitor:
        monitor.note(f"科技日报已发送:{len(items)} 条(来源:{','.join(by_source)})")


if __name__ == "__main__":
    s = Settings.load()
    if not s.news_webhook_url:
        raise SystemExit("未配置 NEWS_WEBHOOK_URL,请参考 .env.example")
    run_news_digest(
        s,
        ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model),
        FeishuClient(s.news_webhook_url, s.news_secret),
        Monitor(None, log_dir=s.log_dir),
    )
