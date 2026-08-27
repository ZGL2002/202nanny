from pathlib import Path

from nanny.config import Settings
from nanny.embeddings import EmbeddingClient
from nanny.errors import NannyError
from nanny.llm import ChatClient
from nanny.rag import RagPipeline
from nanny.ui import build_app
from nanny.vectordb import VectorDB


def main():
    try:
        s = Settings.load()
    except NannyError as e:
        raise SystemExit(f"配置错误:{e}\n请参考 .env.example 创建 .env 并填入 API Key。")
    chat = ChatClient(s.llm_base_url, s.llm_api_key, s.llm_model)
    emb = EmbeddingClient(s.embedding_base_url, s.embedding_api_key, s.embedding_model)
    db = VectorDB(path=str(Path(s.data_dir) / "chroma"), dim=s.embedding_dim)
    app = build_app(RagPipeline(s, chat, emb, db))
    app.launch(server_name="0.0.0.0", server_port=7860)


if __name__ == "__main__":
    main()
