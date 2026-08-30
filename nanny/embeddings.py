import time

from openai import APIConnectionError, OpenAI, RateLimitError

from .errors import NannyError
from .monitor import Monitor

_RETRYABLE = (RateLimitError, APIConnectionError)


class EmbeddingClient:
    """OpenAI 兼容 Embedding 客户端(默认对接 DashScope 千问系)。分批 + 限流退避重试。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        batch_size: int = 10,
        max_retries: int = 3,
        timeout: float = 60.0,
        client: OpenAI | None = None,
        monitor: Monitor | None = None,
    ):
        self.model = model
        self.batch_size = batch_size
        self.max_retries = max_retries
        self._monitor = monitor
        self._cli = client or OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._embed_batch(texts[i : i + self.batch_size]))
        return out

    def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        retries = max(1, self.max_retries)  # max_retries < 1 时至少尝试 1 次
        for attempt in range(retries):
            try:
                resp = self._cli.embeddings.create(model=self.model, input=batch)
                return [d.embedding for d in resp.data]
            except _RETRYABLE as e:
                if attempt == retries - 1:
                    if self._monitor:
                        self._monitor.api_failed("embedding", self.model, str(e))
                    raise NannyError(
                        f"调用 Embedding 失败({self.model}):请检查网络、API Key 与配额。{e}"
                    ) from e
                time.sleep(2**attempt)
            except Exception as e:  # 非可重试错误(鉴权失败、参数错误等)不重试,直接转中文异常
                if self._monitor:
                    self._monitor.api_failed("embedding", self.model, str(e))
                raise NannyError(
                    f"调用 Embedding 失败({self.model}):请检查网络、API Key 与配额。{e}"
                ) from e
        raise NannyError(f"调用 Embedding 失败({self.model}):请检查网络、API Key 与配额。")  # 不可达
