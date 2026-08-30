import base64
import hashlib
import hmac
import json
import socket
import time
import urllib.request

# 级别 → 交互卡片 header 颜色模板;未知级别按 info(蓝)处理
_COLORS = {"info": "blue", "error": "red", "warning": "orange", "recovery": "green"}


class FeishuClient:
    """飞书群自定义机器人 Webhook 客户端。发送失败只返回 False:不抛异常、不重试。"""

    def __init__(self, webhook_url: str, secret: str = "", timeout: float = 5.0):
        self.webhook_url = webhook_url
        self.secret = secret
        self.timeout = timeout

    def send(self, level: str, title: str, lines: list[str], timeout: float | None = None) -> bool:
        try:  # Request 构造也在防护内:病态 URL(无 scheme 等)抛 ValueError 不得逃出 send
            req = urllib.request.Request(
                self.webhook_url,
                data=json.dumps(self._payload(level, title, lines)).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=timeout if timeout is not None else self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return body.get("code", 0) == 0
        except Exception:
            return False

    def _payload(self, level: str, title: str, lines: list[str]) -> dict:
        card: dict = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": _COLORS.get(level, "blue"),
                },
                "elements": [
                    {"tag": "div", "text": {"tag": "lark_md", "content": line}} for line in lines
                ]
                + [
                    {
                        "tag": "note",
                        "elements": [
                            {
                                "tag": "plain_text",
                                "content": f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')} | 主机: {socket.gethostname()}",
                            }
                        ],
                    },
                ],
            },
        }
        if self.secret:
            timestamp = str(int(time.time()))
            # 飞书自定义机器人加签:以 "{timestamp}\n{secret}" 为 key 的 HMAC-SHA256,再 base64
            string_to_sign = f"{timestamp}\n{self.secret}"
            sign = base64.b64encode(
                hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
            ).decode("utf-8")
            card["timestamp"] = timestamp
            card["sign"] = sign
        return card
