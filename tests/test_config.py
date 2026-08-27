import pytest

from nanny.config import Settings
from nanny.errors import NannyError


def test_defaults_when_keys_set(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    env = tmp_path / ".env"  # 不存在,走进程环境变量
    s = Settings.load(env_file=str(env))
    assert s.llm_model == "glm-4-flash"
    assert s.embedding_model == "text-embedding-v4"
    assert s.embedding_dim == 1024
    assert s.chunk_size == 600
    assert s.chunk_overlap == 100
    assert s.top_k == 5
    assert s.data_dir == "./data"


def test_env_file_and_int_parsing(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "LLM_API_KEY=sk-a\nEMBEDDING_API_KEY=sk-b\nCHUNK_SIZE=800\nTOP_K=3\n",
        encoding="utf-8",
    )
    s = Settings.load(env_file=str(env))
    assert s.chunk_size == 800
    assert s.top_k == 3
    assert s.llm_api_key == "sk-a"


def test_process_env_overrides_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-live")
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=sk-file\nEMBEDDING_API_KEY=sk-b\n", encoding="utf-8")
    s = Settings.load(env_file=str(env))
    assert s.llm_api_key == "sk-live"


def test_missing_keys_raise(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    with pytest.raises(NannyError) as e:
        Settings.load(env_file=str(tmp_path / ".env"))
    assert "LLM_API_KEY" in str(e.value)
    assert "EMBEDDING_API_KEY" in str(e.value)
