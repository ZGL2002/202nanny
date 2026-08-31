import time
import urllib.request

from .errors import NannyError

# Solidot 等站点会 403 裸 UA 请求,统一伪装浏览器
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


def fetch_text(url: str, timeout: float = 15.0, retries: int = 3) -> str:
    """带浏览器 UA 的 GET;失败按 2/4/8 秒起步、16 秒封顶的退避重试,最终失败抛 NannyError。"""
    last_error = ""
    for attempt in range(max(1, retries)):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:  # 网络错误、HTTP 错误、超时统一退避(arxiv 限流实测教训)
            last_error = str(e)
            if attempt < retries - 1:
                time.sleep(min(2 ** (attempt + 1), 16))  # 封顶防高次数重试总耗时失控
    raise NannyError(f"抓取失败({url}):{last_error}")
