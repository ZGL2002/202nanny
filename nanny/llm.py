from openai import OpenAI

from .errors import NannyError


class ChatClient:
    """OpenAI 兼容聊天客户端(默认对接智谱 GLM)。client 参数仅供测试注入。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        client: OpenAI | None = None,
    ):
        self.model = model
        self._cli = client or OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def chat(self, system: str, user: str) -> str:
        try:
            resp = self._cli.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0.2,
            )
        except Exception as e:
            raise NannyError(f"调用 LLM 失败({self.model}):请检查网络与 API Key。{e}") from e
        return resp.choices[0].message.content or ""
