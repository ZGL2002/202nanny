import atexit
from pathlib import Path

from nanny.arxiv_digest import PaperStore, fetch_daily, run_arxiv_digest
from nanny.config import Settings
from nanny.embeddings import EmbeddingClient
from nanny.errors import NannyError
from nanny.feishu import FeishuClient
from nanny.llm import ChatClient
from nanny.monitor import Monitor
from nanny.news_digest import known_sources, run_news_digest
from nanny.rag import RagPipeline
from nanny.resources import ResourceMonitor
from nanny.scheduler import ScheduledTask, TaskState, parse_hhmm, prev_run_daily, prev_run_weekly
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
    # 资讯机器人:论文(每日抓取累积 + 周二发送)与新闻(每日一期);未配置 webhook 的不启动
    try:
        state = TaskState(Path(s.data_dir) / "digest_state.json")
        if s.arxiv_webhook_url:
            paper_feishu = FeishuClient(s.arxiv_webhook_url, s.arxiv_secret)
            paper_store = PaperStore(Path(s.data_dir) / "arxiv_store.json")
            fh, fm = parse_hhmm(s.arxiv_fetch_time)
            sh, sm = parse_hhmm(s.arxiv_send_time)
            if not 0 <= s.arxiv_weekday <= 6:
                raise NannyError(f"ARXIV_WEEKDAY 应为 0-6(0=周一),当前:{s.arxiv_weekday}")
            ScheduledTask(
                "arxiv-fetch",
                lambda now: prev_run_daily(now, fh, fm),
                lambda: fetch_daily(s, store=paper_store, monitor=monitor),
                state,
                monitor,
            ).start()
            ScheduledTask(
                "arxiv-send",
                lambda now: prev_run_weekly(now, s.arxiv_weekday, sh, sm),
                lambda: run_arxiv_digest(s, chat, paper_feishu, monitor, store=paper_store),
                state,
                monitor,
            ).start()
        if s.news_webhook_url:
            unknown = [x for x in (y.strip() for y in s.news_sources.split(",")) if x and x not in known_sources()]
            if unknown:
                raise SystemExit(f"未知新闻源:{'、'.join(unknown)}(可选:{'、'.join(known_sources())})")
            news_feishu = FeishuClient(s.news_webhook_url, s.news_secret)
            nh, nm = parse_hhmm(s.news_send_time)
            ScheduledTask(
                "news",
                lambda now: prev_run_daily(now, nh, nm),
                lambda: run_news_digest(s, chat, news_feishu, monitor),
                state,
                monitor,
            ).start()
    except NannyError as e:
        raise SystemExit(f"配置错误:{e}\n请参考 .env.example")
    # 登录凭据两项都配置才启用鉴权;留空 = 无鉴权(仅建议可信内网使用)
    auth = (s.app_username, s.app_password) if s.app_username and s.app_password else None
    app.launch(server_name="0.0.0.0", server_port=7860, auth=auth)


if __name__ == "__main__":
    main()
