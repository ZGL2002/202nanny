import os
from dataclasses import dataclass

from dotenv import dotenv_values

from .errors import NannyError


@dataclass
class Settings:
    llm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    llm_api_key: str = ""
    llm_model: str = "glm-4-flash"
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v4"
    embedding_dim: int = 1024
    chunk_size: int = 600
    chunk_overlap: int = 100
    top_k: int = 5
    data_dir: str = "./data"
    concurrency: int = 16
    app_username: str = ""
    app_password: str = ""
    feishu_webhook_url: str = ""
    feishu_secret: str = ""
    log_dir: str = "./logs"
    monitor_interval_seconds: int = 60
    cpu_alert_percent: int = 90
    gpu_alert_percent: int = 95
    disk_alert_percent: int = 10
    net_alert_mbps: int = 100
    monitor_confirm_ticks: int = 3
    resource_realert_minutes: int = 30

    @classmethod
    def load(cls, env_file: str = ".env") -> "Settings":
        file_env = dotenv_values(env_file) if os.path.exists(env_file) else {}

        def get(name: str, default: str) -> str:
            v = os.environ.get(name) or file_env.get(name)
            if v is None or v.strip() == "":
                return default
            return v.strip()

        def get_int(name: str, default: int) -> int:
            raw = os.environ.get(name) or file_env.get(name)
            if raw is None or raw.strip() == "":
                return default
            try:
                return int(raw)
            except ValueError as e:
                raise NannyError(f"配置项 {name} 不是合法整数:{raw!r}") from e

        s = cls()
        s.llm_base_url = get("LLM_BASE_URL", s.llm_base_url)
        s.llm_api_key = get("LLM_API_KEY", s.llm_api_key)
        s.llm_model = get("LLM_MODEL", s.llm_model)
        s.embedding_base_url = get("EMBEDDING_BASE_URL", s.embedding_base_url)
        s.embedding_api_key = get("EMBEDDING_API_KEY", s.embedding_api_key)
        s.embedding_model = get("EMBEDDING_MODEL", s.embedding_model)
        s.embedding_dim = get_int("EMBEDDING_DIM", s.embedding_dim)
        s.chunk_size = get_int("CHUNK_SIZE", s.chunk_size)
        s.chunk_overlap = get_int("CHUNK_OVERLAP", s.chunk_overlap)
        s.top_k = get_int("TOP_K", s.top_k)
        s.data_dir = get("DATA_DIR", s.data_dir)
        s.concurrency = get_int("CONCURRENCY", s.concurrency)
        s.app_username = get("APP_USERNAME", s.app_username)
        s.app_password = get("APP_PASSWORD", s.app_password)
        s.feishu_webhook_url = get("FEISHU_WEBHOOK_URL", s.feishu_webhook_url)
        s.feishu_secret = get("FEISHU_SECRET", s.feishu_secret)
        s.log_dir = get("LOG_DIR", s.log_dir)
        s.monitor_interval_seconds = get_int("MONITOR_INTERVAL_SECONDS", s.monitor_interval_seconds)
        s.cpu_alert_percent = get_int("CPU_ALERT_PERCENT", s.cpu_alert_percent)
        s.gpu_alert_percent = get_int("GPU_ALERT_PERCENT", s.gpu_alert_percent)
        s.disk_alert_percent = get_int("DISK_ALERT_PERCENT", s.disk_alert_percent)
        s.net_alert_mbps = get_int("NET_ALERT_MBPS", s.net_alert_mbps)
        s.monitor_confirm_ticks = get_int("MONITOR_CONFIRM_TICKS", s.monitor_confirm_ticks)
        s.resource_realert_minutes = get_int("RESOURCE_REALERT_MINUTES", s.resource_realert_minutes)

        missing = [
            n for n, v in (("LLM_API_KEY", s.llm_api_key), ("EMBEDDING_API_KEY", s.embedding_api_key)) if not v
        ]
        if missing:
            raise NannyError(
                f"缺少 API Key,请在 .env 中配置:{'、'.join(missing)}(参考 .env.example)"
            )
        return s
