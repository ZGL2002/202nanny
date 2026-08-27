from types import SimpleNamespace

from nanny.errors import NannyError
from nanny.llm import ChatClient


def _fake_client(reply="回答内容"):
    calls = []

    def create(model, messages, **kw):
        calls.append({"model": model, "messages": messages})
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
