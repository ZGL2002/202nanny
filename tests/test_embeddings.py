import time
from types import SimpleNamespace

import httpx
from openai import AuthenticationError, RateLimitError

from nanny.embeddings import EmbeddingClient
from nanny.errors import NannyError


def _client(dim=4, fail_times=0):
    calls = []
    state = {"fails": fail_times}

    def create(model, input):
        calls.append(list(input))
        if state["fails"] > 0:
            state["fails"] -= 1
            raise RateLimitError(
                message="429 限流",
                response=httpx.Response(429, request=httpx.Request("POST", "http://t")),
                body=None,
            )
        data = [SimpleNamespace(embedding=[float(i == j) for j in range(dim)]) for i in range(len(input))]
        return SimpleNamespace(data=data)

    return SimpleNamespace(embeddings=SimpleNamespace(create=create)), calls


def test_batches_by_batch_size():
    client, calls = _client()
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", batch_size=3, client=client)
    out = e.embed_texts([f"t{i}" for i in range(7)])
    assert [len(c) for c in calls] == [3, 3, 1]  # 7 条按 3 分批
    assert len(out) == 7
    assert out[2] == [0.0, 0.0, 1.0, 0.0]  # 第 3 条 → one-hot 下标 2


def test_retry_on_rate_limit(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, calls = _client(fail_times=2)
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", batch_size=10, client=client)
    out = e.embed_texts(["a", "b"])
    assert len(calls) == 3  # 失败 2 次后第 3 次成功
    assert len(out) == 2


def test_retry_exhausted_raises_nanny(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, _ = _client(fail_times=99)
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", batch_size=10, client=client)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError as e2:
        assert "Embedding" in str(e2)


def test_non_retryable_raises_nanny_without_retry(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    calls = []

    def create(model, input):
        calls.append(list(input))
        raise AuthenticationError(
            message="401 无效 Key",
            response=httpx.Response(401, request=httpx.Request("POST", "http://t")),
            body=None,
        )

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", batch_size=10, client=client)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError as e2:
        assert "Embedding" in str(e2)
    assert len(calls) == 1  # 非可重试错误不重试,仅调用一次


class FakeMonitor:
    def __init__(self):
        self.api_failures = []

    def api_failed(self, where, model, error):
        self.api_failures.append((where, model, error))


def test_retry_exhausted_notifies_monitor(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    client, _ = _client(fail_times=99)
    m = FakeMonitor()
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", client=client, monitor=m)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert len(m.api_failures) == 1
    assert m.api_failures[0][:2] == ("embedding", "m")


def test_non_retryable_notifies_monitor():
    calls = []

    def create(model, input):
        calls.append(list(input))
        raise AuthenticationError(
            message="401 无效 Key",
            response=httpx.Response(401, request=httpx.Request("POST", "http://t")),
            body=None,
        )

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    m = FakeMonitor()
    e = EmbeddingClient(base_url="http://x", api_key="k", model="m", client=client, monitor=m)
    try:
        e.embed_texts(["a"])
        assert False, "应当抛出 NannyError"
    except NannyError:
        pass
    assert m.api_failures and m.api_failures[0][:2] == ("embedding", "m")
    assert len(calls) == 1
