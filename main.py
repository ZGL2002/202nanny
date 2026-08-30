import atexit
from pathlib import Path

from nanny.config import Settings
from nanny.embeddings import EmbeddingClient
from nanny.errors import NannyError
from nanny.feishu import FeishuClient
from nanny.llm import ChatClient
from nanny.monitor import Monitor
from nanny.rag import RagPipeline
from nanny.resources import ResourceMonitor
from nanny.ui import build_app
from nanny.vectordb import VectorDB


def main():
    try:
        s = Settings.load()
    except NannyError as e:
        raise SystemExit(f"配置错误:{e}\n请参考 .env.example 创建 .env 并填入 API Key。")
    # 监控:webhook 配置了才建飞书客户端,否则仅本地日志
    monitor = Monitor(
        notifier=FeishuClient(s.feishu_webhook_url, s.feishu_secret) if s.feishu_webhook_url else None,
        log_dir=s.log_dir,
    )
    chat = ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model, monitor=monitor)
    emb = EmbeddingClient(s.embedding_base_url, s.embedding_api_key, s.embedding_model, monitor=monitor)
    db = VectorDB(path=str(Path(s.data_dir) / "chroma"), dim=s.embedding_dim)
    app = build_app(RagPipeline(s, chat, emb, db, monitor=monitor))
    ResourceMonitor(s, monitor).start()
    monitor.service_started(llm_model=s.llm_model, feishu_on=bool(s.feishu_webhook_url))
    atexit.register(monitor.service_stopped)
    # 登录凭据两项都配置才启用鉴权;留空 = 无鉴权(仅建议可信内网使用)
    auth = (s.app_username, s.app_password) if s.app_username and s.app_password else None
    app.launch(server_name="0.0.0.0", server_port=7860, auth=auth)


if __name__ == "__main__":
    main()
