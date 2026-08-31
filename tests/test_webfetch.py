import urllib.error

import pytest

from nanny.errors import NannyError
from nanny.webfetch import USER_AGENT, fetch_text

URL = "https://example.com/feed"


class FakeResp:
    def __init__(self, body: str):
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_success_returns_text_with_browser_ua(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["ua"] = req.get_header("User-agent")
        captured["timeout"] = timeout
        return FakeResp("<rss>ok</rss>")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    out = fetch_text(URL)
    assert out == "<rss>ok</rss>"
    assert captured["ua"] == USER_AGENT and "Mozilla" in captured["ua"]
    assert captured["timeout"] == 15.0


def test_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr("nanny.webfetch.time.sleep", lambda s: None)
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "Rate exceeded", {}, None)  # type: ignore[arg-type]
        return FakeResp("good")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    assert fetch_text(URL) == "good"
    assert len(calls) == 3  # 2 次失败 + 第 3 次成功


def test_exhausted_retries_raises_nanny(monkeypatch):
    monkeypatch.setattr("nanny.webfetch.time.sleep", lambda s: None)

    def fake_urlopen(req, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr("nanny.webfetch.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(NannyError, match="抓取失败"):
        fetch_text(URL, retries=2)
