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
    assert s.concurrency == 16
    assert s.app_username == ""
    assert s.app_password == ""


def test_concurrency_and_auth_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    monkeypatch.setenv("CONCURRENCY", "32")
    monkeypatch.setenv("APP_USERNAME", "lab")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.concurrency == 32
    assert s.app_username == "lab"
    assert s.app_password == "secret"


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


def test_invalid_int_raises_nanny(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    env = tmp_path / ".env"
    env.write_text("CHUNK_SIZE=abc\n", encoding="utf-8")
    with pytest.raises(NannyError) as e:  # 两个 Key 均已配置,只有整数解析失败
        Settings.load(env_file=str(env))
    assert "CHUNK_SIZE" in str(e.value)
    assert "abc" in str(e.value)


def test_monitor_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.feishu_webhook_url == ""
    assert s.feishu_secret == ""
    assert s.log_dir == "./logs"
    assert s.monitor_interval_seconds == 60
    assert s.cpu_alert_percent == 90
    assert s.gpu_alert_percent == 95
    assert s.disk_alert_percent == 10
    assert s.net_alert_mbps == 100
    assert s.monitor_confirm_ticks == 3
    assert s.resource_realert_minutes == 30


def test_monitor_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    for k, v in {
        "FEISHU_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/t",
        "FEISHU_SECRET": "sec",
        "LOG_DIR": "./mylogs",
        "MONITOR_INTERVAL_SECONDS": "30",
        "CPU_ALERT_PERCENT": "80",
        "DISK_ALERT_PERCENT": "20",
        "NET_ALERT_MBPS": "50",
        "MONITOR_CONFIRM_TICKS": "5",
        "RESOURCE_REALERT_MINUTES": "15",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.feishu_webhook_url.endswith("hook/t")
    assert s.feishu_secret == "sec"
    assert s.log_dir == "./mylogs"
    assert s.monitor_interval_seconds == 30
    assert s.cpu_alert_percent == 80
    assert s.disk_alert_percent == 20
    assert s.net_alert_mbps == 50
    assert s.monitor_confirm_ticks == 5
    assert s.resource_realert_minutes == 15


def test_digest_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.arxiv_webhook_url == ""
    assert s.arxiv_secret == ""
    assert s.news_webhook_url == ""
    assert s.news_secret == ""
    assert s.arxiv_weekday == 1
    assert s.arxiv_fetch_time == "06:00"
    assert s.arxiv_send_time == "09:00"
    assert s.arxiv_categories == "cs.AI,cs.CL,cs.CR,cs.LG"
    assert "safety" in s.arxiv_keywords and "alignment" in s.arxiv_keywords
    assert s.arxiv_max_papers == 20
    assert s.news_send_time == "09:00"
    assert s.news_max_items == 20
    assert s.news_sources == "hn,solidot,verge,techcrunch"


def test_digest_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-a")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-b")
    for k, v in {
        "ARXIV_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/p",
        "ARXIV_SECRET": "sp",
        "NEWS_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/n",
        "ARXIV_WEEKDAY": "3",
        "ARXIV_FETCH_TIME": "07:30",
        "ARXIV_SEND_TIME": "10:00",
        "ARXIV_MAX_PAPERS": "15",
        "NEWS_MAX_ITEMS": "10",
        "NEWS_SOURCES": "hn,solidot",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings.load(env_file=str(tmp_path / ".env"))
    assert s.arxiv_webhook_url.endswith("hook/p")
    assert s.arxiv_secret == "sp"
    assert s.news_webhook_url.endswith("hook/n")
    assert s.arxiv_weekday == 3
    assert s.arxiv_fetch_time == "07:30"
    assert s.arxiv_send_time == "10:00"
    assert s.arxiv_max_papers == 15
    assert s.news_max_items == 10
    assert s.news_sources == "hn,solidot"
