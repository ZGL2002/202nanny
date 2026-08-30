import time

from openai import OpenAI, RateLimitError, APIConnectionError

from .errors import NannyError
from .monitor import Monitor

_RETRYABLE = (RateLimitError, APIConnectionError)


class ChatClient:
    """OpenAI 兼容聊天客户端(默认对接智谱 GLM)。限流/断连退避重试,client 参数仅供测试注入。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        max_retries: int = 3,
        client: OpenAI | None = None,
        monitor: Monitor | None = None,
    ):
        self.model = model
        self.max_retries = max_retries
        self._monitor = monitor
        self._cli = client or OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def chat(self, system: str, user: str) -> str:
        retries = max(1, self.max_retries)
        for attempt in range(retries):
            try:
                resp = self._cli.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.2,
                )
                return resp.choices[0].message.content or ""
            except _RETRYABLE as e:
                if attempt == retries - 1:
                    if self._monitor:
                        self._monitor.api_failed("chat", self.model, str(e))
                    raise NannyError(
                        f"调用 LLM 失败({self.model}):请检查网络、API Key 与配额。{e}"
                    ) from e
                time.sleep(2**attempt)
            except Exception as e:
                if self._monitor:
                    self._monitor.api_failed("chat", self.model, str(e))
                raise NannyError(f"调用 LLM 失败({self.model}):请检查网络与 API Key。{e}") from e
        raise NannyError(f"调用 LLM 失败({self.model}):重试轮次异常终止")  # 不可达兜底
