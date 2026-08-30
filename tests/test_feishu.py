import base64
import hashlib
import hmac
import json
import urllib.error

from nanny.feishu import FeishuClient

URL = "https://open.feishu.cn/open-apis/bot/v2/hook/test"


class FakeResp:
    def __init__(self, body: dict):
        self._body = body

    def read(self) -> bytes:
        return json.dumps(self._body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _capture_urlopen(monkeypatch, body: dict):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return FakeResp(body)

    monkeypatch.setattr("nanny.feishu.urllib.request.urlopen", fake_urlopen)
    return captured


def test_card_structure_and_success(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    ok = FeishuClient(URL).send("error", "❌ 入库失败", ["文件: a.pdf", "原因: 解析失败"])
    assert ok is True
    body = json.loads(captured["req"].data.decode("utf-8"))
    assert body["msg_type"] == "interactive"
    assert body["card"]["header"]["template"] == "red"
    assert body["card"]["header"]["title"]["content"] == "❌ 入库失败"
    divs = [e["text"]["content"] for e in body["card"]["elements"] if e["tag"] == "div"]
    assert divs == ["文件: a.pdf", "原因: 解析失败"]
    notes = [e for e in body["card"]["elements"] if e["tag"] == "note"]
    assert notes and "时间: " in notes[0]["elements"][0]["content"]  # 脚注带「时间: 」前缀
    assert "主机: " in notes[0]["elements"][0]["content"]  # 脚注带主机名


def test_level_color_mapping(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    client = FeishuClient(URL)
    for level, color in [
        ("info", "blue"),
        ("error", "red"),
        ("warning", "orange"),
        ("recovery", "green"),
        ("未知级别", "blue"),  # 未知按 info 处理
    ]:
        assert client.send(level, "标题", ["内容"]) is True
        body = json.loads(captured["req"].data.decode("utf-8"))
        assert body["card"]["header"]["template"] == color


def test_sign_payload_when_secret_set(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    assert FeishuClient(URL, secret="mysecret").send("info", "标题", ["内容"]) is True
    body = json.loads(captured["req"].data.decode("utf-8"))
    ts = body["timestamp"]
    # 飞书加签规则:以 "{timestamp}\n{secret}" 为 key 的 HMAC-SHA256 再 base64
    expected = base64.b64encode(
        hmac.new(f"{ts}\nmysecret".encode("utf-8"), digestmod=hashlib.sha256).digest()
    ).decode("utf-8")
    assert body["sign"] == expected


def test_no_sign_without_secret(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    FeishuClient(URL).send("info", "标题", ["内容"])
    body = json.loads(captured["req"].data.decode("utf-8"))
    assert "sign" not in body and "timestamp" not in body


def test_malformed_webhook_url_returns_false():
    # 病态 URL:无 scheme 使 Request 构造即抛 ValueError,内嵌换行在发送阶段抛异常——都不得逃出 send
    for bad in ["open.feishu.cn/open-apis/bot/v2/hook/x", "https://open.feishu.cn/open-apis/bot/v2/hook/a\nb"]:
        assert FeishuClient(bad).send("info", "标题", ["内容"]) is False


def test_http_error_returns_false(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr("nanny.feishu.urllib.request.urlopen", fake_urlopen)
    assert FeishuClient(URL).send("info", "标题", ["内容"]) is False


def test_nonzero_code_returns_false(monkeypatch):
    _capture_urlopen(monkeypatch, {"code": 9499, "msg": "sign match fail or timestamp expired"})
    assert FeishuClient(URL, secret="s").send("info", "标题", ["内容"]) is False


def test_timeout_override_used(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"code": 0})
    FeishuClient(URL, timeout=5.0).send("info", "标题", ["内容"], timeout=3.0)
    assert captured["timeout"] == 3.0
