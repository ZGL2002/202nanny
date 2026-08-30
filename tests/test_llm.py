import time
from types import SimpleNamespace

import httpx
from openai import RateLimitError

from nanny.errors import NannyError
from nanny.llm import ChatClient


def _fake_client(reply="回答内容", fail_times=0):
    calls = []
    state = {"fails": fail_times}

    def create(model, messages, **kw):
        calls.append({"model": model, "messages": messages})
        if state["fails"] > 0:
            state["fails"] -= 1
            raise RateLimitError(
                message="429 限流",
                response=httpx.Response(429, request=httpx.Request("POST", "http://t")),
                body=None,
            )
        msg = SimpleNamespace(content=reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    return client, calls


def test_chat_returns_content_and_passes_prompt():
    client, calls = _fake_client(reply="论文用了对比学习方法")
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client)
    out = c.chat(system="你是助手", user="问题?")
    assert out == "论文用了对比学习方法"
    assert len(calls) == 1
    assert calls[0]["messages"] == [
        {"role": "system", "content": "你是助手"},
        {"role": "user", "content": "问题?"},
    ]


def test_chat_wraps_errors():
    def create(model, messages, **kw):
        raise RuntimeError("network down")

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError as e:
        assert "glm-4-flash" in str(e)


def test_chat_retries_on_rate_limit(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, calls = _fake_client(fail_times=2)
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client)
    out = c.chat("s", "u")
    assert out == "回答内容"  # 失败 2 次后第 3 次成功
    assert len(calls) == 3


def test_chat_retry_exhausted_raises_nanny(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, calls = _fake_client(fail_times=99)
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError as e:
        assert "glm-4-flash" in str(e)
    assert len(calls) == 3  # max_retries 默认 3,不无限重试


class FakeMonitor:
    def __init__(self):
        self.api_failures = []

    def api_failed(self, where, model, error):
        self.api_failures.append((where, model, error))


def test_retry_exhausted_notifies_monitor(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, _ = _fake_client(fail_times=99)
    m = FakeMonitor()
    c = ChatClient(base_url="http://x", api_key="k", model="glm-4-flash", client=client, monitor=m)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert len(m.api_failures) == 1
    where, model, error = m.api_failures[0]
    assert where == "chat" and model == "glm-4-flash" and error


def test_non_retryable_notifies_monitor():
    def create(model, messages, **kw):
        raise RuntimeError("network down")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    m = FakeMonitor()
    c = ChatClient(base_url="http://x", api_key="k", model="m2", client=client, monitor=m)
    try:
        c.chat("s", "u")
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert m.api_failures and m.api_failures[0][:2] == ("chat", "m2")
