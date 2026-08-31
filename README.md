# 202保姆

内部实验室助手。当前提供毕业论文 RAG 问答、日志监控与飞书异常通知、论文周报与科技日报机器人(规划中:天气/美食景点)。

## 快速开始

```bash
conda create -n nanny python=3.11 -y
conda run -n nanny pip install -r requirements.txt
cp .env.example .env   # 填入 LLM_API_KEY(智谱)与 EMBEDDING_API_KEY(阿里 DashScope)
conda run -n nanny python main.py
```

浏览器打开 http://<服务器IP>:7860 :「文档库」页上传 PDF/Word 毕业论文并入库;「问答」页提问,回答附文件名、页码与入库版本时间。

## 多人使用(约百人规模)

- `CONCURRENCY`:问答并发数,默认 16,按 API 配额调整;限流自动退避重试(问答与向量化均支持)。
- `APP_USERNAME` / `APP_PASSWORD`:两项都填即启用网页登录;留空则无鉴权,仅建议可信内网。
- 重复问题自动命中缓存(问题向量与答案),入库或删除文档后缓存自动失效。
- 更大规模(多副本部署)需换独立向量库服务:`nanny/vectordb.py` 接口已隔离,后续可加 Milvus 实现;原稿在 `data/uploads/`,可重建索引。

换 LLM/Embedding 供应商:改 `.env` 里的 `*_BASE_URL / *_MODEL`(均走 OpenAI 兼容协议)。

## 日志监控与飞书通知

服务运行的关键事件一律先写本地日志,配置飞书机器人后同时推送到群:

- **创建机器人**:群设置 → 群机器人 → 添加「自定义机器人」→ 复制 Webhook 地址填入 `.env` 的 `FEISHU_WEBHOOK_URL`;若机器人开启签名校验,把密钥填入 `FEISHU_SECRET`。`FEISHU_WEBHOOK_URL` 留空则只记本地日志、不推送。
- **推送事件**:文档入库(含失败)、文档删除、LLM/Embedding API 最终失败、服务启停、资源告警(CPU/GPU 过载、磁盘剩余不足、流量异常)。资源告警连续 3 次超限才触发,恢复时发绿色通知,持续异常每 30 分钟重报。
- **本地日志**:`LOG_DIR`(默认 `./logs`,日志文件 `nanny.log`,5MB 轮转 × 3 份)。

巡检间隔与告警阈值均可通过 `.env` 调整:

| 变量 | 默认 | 含义 |
| --- | --- | --- |
| `MONITOR_INTERVAL_SECONDS` | 60 | 巡检间隔(秒) |
| `CPU_ALERT_PERCENT` | 90 | CPU 使用率 ≥ 阈值告警(%) |
| `GPU_ALERT_PERCENT` | 95 | GPU 使用率 ≥ 阈值告警(%) |
| `DISK_ALERT_PERCENT` | 10 | 磁盘剩余 < 阈值告警(%) |
| `NET_ALERT_MBPS` | 100 | 网络流量 ≥ 阈值告警(MB/s) |
| `MONITOR_CONFIRM_TICKS` | 3 | 连续超限多少轮才告警 |
| `RESOURCE_REALERT_MINUTES` | 30 | 持续异常的重报间隔(分钟) |

已知局限:`kill -9` 强杀不会发停止通知;GPU 监控需可选安装 `pip install pynvml`(仅支持 NVIDIA 显卡);资源阈值修改需重启服务生效,重启后告警状态清零、不会补发恢复通知,恢复通知在指标自然回落时触发(验证恢复绿卡可临时设 `CPU_ALERT_PERCENT=1` 等待空闲)。

## 论文周报与科技日报

两个资讯机器人共用同一服务进程,各自配置独立的飞书机器人;webhook 留空则对应机器人不启动:

- **创建机器人**:方式同监控机器人(群设置 → 群机器人 → 添加「自定义机器人」),分别把 Webhook 地址填入 `.env` 的 `ARXIV_WEBHOOK_URL`(论文周报)与 `NEWS_WEBHOOK_URL`(科技日报);若开启签名校验,把密钥对应填入 `ARXIV_SECRET` / `NEWS_SECRET`。
- **发送节奏**:论文每天 06:00 增量抓取累积(`ARXIV_FETCH_TIME`),每周二 09:00(`ARXIV_WEEKDAY` / `ARXIV_SEND_TIME`)统一发送最新 20 篇(`ARXIV_MAX_PAPERS`);新闻每天 09:00 发送 20 条(`NEWS_SEND_TIME` / `NEWS_MAX_ITEMS`)。
- **筛选口径与来源**:论文按 arxiv 类别 + 关键词筛选(`ARXIV_CATEGORIES` / `ARXIV_KEYWORDS` 均可配置);新闻默认源为 Hacker News、Solidot、The Verge、TechCrunch(`NEWS_SOURCES` 可删减)。
- **手动验收**:配好 webhook 后执行 `conda run -n nanny python -m nanny.arxiv_digest` 或 `conda run -n nanny python -m nanny.news_digest`,立即出一期。

已知局限:Telegram(服务器网络不可达)与 Twitter/X(无免费 API)不支持;论文抓取走 arXiv 官方 RSS(按类别,每日一期),本网络到 arxiv 域名连通性时常抖动,抓取带 10 次退避重试(间隔 2/4/8 秒起步、16 秒封顶,约 2 分钟),连续失败则本期跳过、下一周期自愈;RSS 每日一期,服务停机期间的档期无法回补;错过的发送在下次启动时补发最近一期,发送失败则本期放弃。

## 开发

```bash
conda run -n nanny python -m pytest -v   # 离线,全部打桩
```

架构与决策见 `docs/superpowers/specs/2026-08-27-rag-core-design.md`。
