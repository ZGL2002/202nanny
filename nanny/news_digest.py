import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass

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
