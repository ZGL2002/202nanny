import nanny.news_digest as news
from nanny.config import Settings
from nanny.news_digest import NewsItem, mix_news, normalize_url, parse_feed, parse_hn

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Solidot</title>
  <item><title>量子计算机新突破</title><link>https://www.solidot.org/story/1</link></item>
  <item><title>Linux 内核发布</title><link>https://www.solidot.org/story/2?from=rss</link></item>
  <item><title>无链接条目</title></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>The Verge</title>
  <entry>
    <title>iPhone 20 review</title>
    <link rel="alternate" href="https://www.theverge.com/iphone-20"/>
    <published>2026-08-30T10:00:00Z</published>
  </entry>
</feed>"""

HN_JSON = """{"hits": [
  {"title": "Show HN: A new database", "url": "https://example.com/db", "points": 350, "objectID": "1"},
  {"title": "Ask HN: 无外链讨论", "url": null, "points": 120, "objectID": "2"}
]}"""


def test_parse_feed_rss_and_atom():
    rss = parse_feed(RSS, "Solidot")
    assert [(i.title, i.url) for i in rss] == [
        ("量子计算机新突破", "https://www.solidot.org/story/1"),
        ("Linux 内核发布", "https://www.solidot.org/story/2?from=rss"),  # link 原样保留,去重时再归一
    ]
    atom = parse_feed(ATOM, "The Verge")
    assert atom[0].url == "https://www.theverge.com/iphone-20"


def test_parse_hn_falls_back_to_discussion_page():
    items = parse_hn(HN_JSON)
    assert items[0].score == 350 and items[0].source == "Hacker News"
    assert items[1].url == "https://news.ycombinator.com/item?id=2"  # 无外链用讨论页


def test_normalize_url():
    assert normalize_url("https://a.com/x/") == "http://a.com/x"
    assert normalize_url("http://a.com/x?utm=1#top") == "http://a.com/x"
    assert normalize_url("https://a.com/x") == normalize_url("http://a.com/x/")


def test_mix_news_round_robin_and_dedupe():
    a = [NewsItem(f"A{i}", f"http://a.com/{i}", "A") for i in range(3)]
    b = [NewsItem(f"B{i}", f"http://b.com/{i}", "B") for i in range(3)]
    dup = NewsItem("A0 重复", "https://a.com/0", "B")  # 与 A0 同 URL(协议/尾斜杠差异)
    out = mix_news({"a": a, "b": b + [dup]}, 4)
    assert [i.title for i in out] == ["A0", "B0", "A1", "B1"]  # 轮转 + 去重
    out2 = mix_news({"a": a, "b": b}, 10)
    assert len(out2) == 6  # 凑不满时全给
    assert mix_news({}, 5) == []


class FakeChat:
    def __init__(self, reply="今日热点综述。"):
        self.reply = reply
        self.calls = []

    def chat(self, system, user):
        self.calls.append(user)
        return self.reply


class FakeFeishu:
    def __init__(self):
        self.sent = []

    def send(self, level, title, lines):
        self.sent.append((level, title, list(lines)))
        return True


class FakeMonitor:
    def __init__(self):
        self.notes = []

    def note(self, message):
        self.notes.append(message)


def test_known_sources_registry():
    assert set(news.known_sources()) >= {"hn", "solidot", "verge", "techcrunch"}


def test_run_digest_single_card(monkeypatch):
    monkeypatch.setattr(news, "fetch_text", lambda url: HN_JSON if "algolia" in url else RSS)
    chat = FakeChat()
    feishu = FakeFeishu()
    s = Settings(news_sources="hn,solidot", news_max_items=4)
    news.run_news_digest(s, chat, feishu)
    assert len(feishu.sent) == 1  # 单卡
    level, title, lines = feishu.sent[0]
    assert "科技日报" in title and level == "info"
    assert lines[0] == "今日热点综述。"
    joined = "\n".join(lines)
    assert "Show HN: A new database" in joined and "量子计算机新突破" in joined
    assert "|Hacker News" in joined and "|Solidot" in joined
    assert len(chat.calls) == 1  # 只调一次 LLM(综述)


def test_run_digest_one_source_fails_others_survive(monkeypatch):
    def flaky(url):
        if "algolia" in url:
            raise news.NannyError("抓取失败:hn")
        return RSS

    monkeypatch.setattr(news, "fetch_text", flaky)
    m = FakeMonitor()
    feishu = FakeFeishu()
    s = Settings(news_sources="hn,solidot")
    news.run_news_digest(s, FakeChat(), feishu, monitor=m)
    assert any("hn" in n for n in m.notes)  # 失败被记录
    assert len(feishu.sent) == 1 and "量子计算机" in "\n".join(feishu.sent[0][2])


def test_run_digest_all_sources_fail_no_card(monkeypatch):
    def boom(url):
        raise news.NannyError("抓取失败:x")

    monkeypatch.setattr(news, "fetch_text", boom)
    m = FakeMonitor()
    feishu = FakeFeishu()
    news.run_news_digest(Settings(), FakeChat(), feishu, monitor=m)
    assert feishu.sent == []
    assert any("全部新闻源" in n for n in m.notes)


def test_run_digest_llm_failure_omits_overview(monkeypatch):
    monkeypatch.setattr(news, "fetch_text", lambda url: RSS)

    def _raise(system, user):
        raise RuntimeError("LLM down")

    chat = FakeChat()
    chat.chat = _raise
    feishu = FakeFeishu()
    news.run_news_digest(Settings(news_sources="solidot", news_max_items=2), chat, feishu)
    assert len(feishu.sent) == 1
    assert feishu.sent[0][2][0].startswith("[")  # 综述省略,首行直接是新闻


class FailingFeishu(FakeFeishu):
    def send(self, level, title, lines):
        super().send(level, title, lines)
        return False


def test_run_digest_send_failure_notes_skipped(monkeypatch):
    monkeypatch.setattr(news, "fetch_text", lambda url: RSS)
    m = FakeMonitor()
    feishu = FailingFeishu()
    news.run_news_digest(Settings(news_sources="solidot", news_max_items=2), FakeChat(), feishu, monitor=m)
    assert len(feishu.sent) == 1  # 卡仍尝试发送
    assert any("推送失败" in n for n in m.notes)  # 日志如实记失败
    assert not any("已发送" in n for n in m.notes)  # 不再误报成功


def test_mix_news_never_exceeds_total():
    a = [NewsItem(f"A{i}", f"http://a.com/{i}", "A") for i in range(5)]
    b = [NewsItem(f"B{i}", f"http://b.com/{i}", "B") for i in range(5)]
    c = [NewsItem(f"C{i}", f"http://c.com/{i}", "C") for i in range(5)]
    d = [NewsItem(f"D{i}", f"http://d.com/{i}", "D") for i in range(5)]
    out = mix_news({"a": a, "b": b, "c": c, "d": d}, 5)  # 4 源轮转一轮 +4,18→22 曾超采
    assert len(out) == 5  # 凑满即停,绝不超过 total
