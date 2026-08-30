# 202保姆 — 日志监控 + 飞书通知设计

日期:2026-08-30
状态:已与用户确认方案与设计,待审阅
前置:实现 2026-08-27-rag-core-design.md 第 9 节预留的"日志监控 + 飞书通知"拓展项

## 1. 背景与目标

RAG 问答已上线,实验室多人使用。需要掌握两类信息:一是**业务事件**(谁上传/更新/删除了文档、服务启停),二是**服务器异常**(LLM/Embedding API 最终失败、CPU/GPU 过载、磁盘剩余不足 10%、网络流量异常)。本期新增日志监控子系统:重要事件落地本地日志,并自动推送飞书群。

成功标准:
1. 配置飞书 webhook 后:上传/入库文档 → 群里收到蓝色卡片;删除文档、服务启停同理;
2. 故意填错 API Key 触发问答 → 收到红色"API 调用失败"卡片,同时业务返回原有中文报错不受影响;
3. 把 `DISK_ALERT_PERCENT` 调到 99 → 巡检连续 3 次后收到橙色告警,调回后收到绿色恢复通知;
4. 不配置 `FEISHU_WEBHOOK_URL` → 不推飞书,`logs/nanny.log` 仍有完整事件记录,一切功能正常;
5. `conda run -n nanny python -m pytest -v` 全绿(离线)。

## 2. 已确认的决策

| 决策点 | 结论 |
|---|---|
| 飞书接入 | 群自定义机器人 Webhook(不做自建应用);支持可选加签 |
| 通知事件 | 文档上传/更新入库(含失败)、文档删除、LLM/Embedding API 最终失败、服务启停、资源告警(CPU/GPU 过载、磁盘剩余不足、流量异常) |
| 本地日志 | 标准库 logging + RotatingFileHandler(5MB × 3 份) |
| 实现方案 | 方案 A:三个小模块(feishu / monitor / resources)+ 业务埋点构造注入,否决纯 logging-handler 路线与事件总线(过度设计) |
| 核心原则 | 通知绝不阻塞、绝不破坏业务流程;未配置时零影响 |

## 3. 架构

在现有单体内并列新增三个模块,复用 `Settings` 配置机制与 main.py 的组装(DI)风格:

```
┌────────────────────────────────────────────┐
│ main.py  组装:FeishuClient(可选)→ Monitor │
│   → 注入 ChatClient / EmbeddingClient /     │
│     RagPipeline(均为可选参数,默认 None)   │
│   → service_started + 拉起资源巡检线程      │
├────────────────────────────────────────────┤
│ nanny/monitor.py   Monitor 门面             │
│   本地轮转日志 + 分发飞书(后台线程发送)    │
├──────────────────┬─────────────────────────┤
│ nanny/feishu.py  │ nanny/resources.py      │
│ Webhook 客户端    │ psutil/GPU 采样 + 阈值  │
│ 卡片/加签/超时    │ 状态机 + 守护巡检线程   │
└──────────────────┴─────────────────────────┘
```

埋点位置:UI 层(`ui.py`)不埋点,全部在核心层,避免双发:
- `rag.py ingest()`:成功 → 入库事件;异常 → 失败事件(通知后 re-raise,UI 仍显示 ❌);
- `rag.py delete()`:删除成功 → 删除事件;
- `llm.py` / `embeddings.py`:重试耗尽与非可重试异常包装 `NannyError` 前 → API 失败事件;
- `main.py`:启动通知 + atexit 停止通知 + 启动巡检线程。

## 4. 配置项(config.py 扩展)

`Settings` 新增字段(命名沿用现有小写下划线风格):

| 环境变量 | 字段 | 默认 | 说明 |
|---|---|---|---|
| `FEISHU_WEBHOOK_URL` | `feishu_webhook_url` | 空 | 空 = 不推飞书,仅本地日志 |
| `FEISHU_SECRET` | `feishu_secret` | 空 | 可选,自定义机器人加签密钥 |
| `LOG_DIR` | `log_dir` | `./logs` | 日志目录 |
| `MONITOR_INTERVAL_SECONDS` | `monitor_interval_seconds` | 60 | 巡检周期(秒) |
| `CPU_ALERT_PERCENT` | `cpu_alert_percent` | 90 | CPU 利用率超过即异常 |
| `GPU_ALERT_PERCENT` | `gpu_alert_percent` | 95 | GPU 利用率超过即异常 |
| `DISK_ALERT_PERCENT` | `disk_alert_percent` | 10 | 磁盘**剩余**百分比低于即异常 |
| `NET_ALERT_MBPS` | `net_alert_mbps` | 100 | 网络收发合计速率超过即异常(MB/s,≈800Mbps) |
| `MONITOR_CONFIRM_TICKS` | `monitor_confirm_ticks` | 3 | 连续 N 次超限才告警(防瞬时毛刺) |
| `RESOURCE_REALERT_MINUTES` | `resource_realert_minutes` | 30 | 持续异常未恢复时的重报间隔(分钟) |

整数项用现有 `get_int`(非法值启动即中文报错);webhook 与 secret 缺失不报错(功能可选)。

## 5. 模块设计

### feishu.py

`FeishuClient(webhook_url: str, secret: str = "", timeout: float = 5.0)`,标准库 `urllib.request` 发送(零新 HTTP 依赖),`send(level: str, title: str, lines: list[str]) -> bool`:

- 消息为交互卡片(`msg_type: interactive`):header 标题 + 颜色模板,正文为 `lark_md` 逐行字段。颜色:`info`→blue、`error`→red、`warning`→orange、`recovery`→green;未知 level 按蓝处理。
- 卡片脚注统一附 `时间: %Y-%m-%d %H:%M:%S | 主机: {socket.gethostname()}`,多机部署时可区分来源。
- 配置了 secret 则按飞书自定义机器人规则加签:`string_to_sign = f"{timestamp}\n{secret}"`,以该串为 key 做 HMAC-SHA256 后 base64,payload 附 `timestamp` 与 `sign`。
- 返回 bool:HTTP 200 且响应 JSON `code == 0` 为成功;任何异常(网络错误、超时、非 0 code 如频控)返回 False,由调用方记本地日志,**不重试、不上抛**。

### monitor.py

`Monitor(notifier: FeishuClient | None, log_dir: str | Path)`:

- 初始化 `logging.getLogger("nanny")`(propagate=False,避免与 Gradio 的 root 配置重复输出),挂 `RotatingFileHandler(log_dir/nanny.log, maxBytes=5MB, backupCount=3, encoding="utf-8")`,格式 `%(asctime)s [%(levelname)s] %(message)s`。
- 每个事件方法 = 本地一行结构化日志 + 可选飞书推送;推送统一丢 daemon 线程执行(事件稀疏,无需队列),`notifier` 为 None 时只写本地。
- 事件方法与消息内容:

| 方法 | 本地级别 | 飞书颜色 | 卡片内容示例 |
|---|---|---|---|
| `document_ingested(source, n_chunks, n_chars)` | INFO | 蓝 | 📥 文档入库:文件、块数、字数 |
| `document_ingest_failed(source, error)` | ERROR | 红 | ❌ 入库失败:文件、原因 |
| `document_deleted(source)` | INFO | 蓝 | 🗑️ 文档删除:文件名 |
| `api_failed(where, model, error)` | ERROR | 红 | ⚠️ API 调用失败:chat/embedding、模型、原因 |
| `service_started()` | INFO | 蓝 | 🟢 服务启动:模型名、webhook 是否启用 |
| `service_stopped()` | INFO | 蓝 | ⏹️ 服务已停止 |
| `resource_alert(kind, detail)` | WARNING | 橙 | 🚨 资源异常:指标与数值 |
| `resource_recovered(kind, detail)` | INFO | 绿 | ✅ 资源恢复:指标与数值 |

- `service_stopped()` 例外:由 `atexit` 触发时**同步**发送(超时 3s),保证退出前消息真正发出;失败仅记本地。
- 所有事件方法自身 try/except 包裹:通知链路任何异常只写本地 WARNING,绝不向上抛。

### resources.py

采样与判断分离,保证可离线单测:

- **采样层** `sample() -> dict[str, MetricSample]`:阈值比较在采样层完成(各指标方向不同:CPU/网络为"超过"、磁盘为"剩余低于"),状态机只看结论。`MetricSample(key, detail, violated)`:`key` 为指标标识(如 `cpu`、`disk:/`、`net`),`detail` 为人话描述(如 `CPU 96%(阈值 90%)`),`violated` 为是否超限。实现:`psutil.cpu_percent(interval=None)`(CPU,依赖上次调用区间)、`shutil.disk_usage()`(磁盘剩余 %,根盘与 `DATA_DIR` 所在盘都查,`os.stat().st_dev` 相同则只查一次)、`psutil.net_io_counters()` 差分(收发合计 MB/s);GPU 用 `pynvml`(可选项,未安装或无 N 卡 → 该指标缺席,启动时本地日志记一次说明)。首轮流只做基线(CPU 区间与网络差分都需要前值),不参与判定。
- **状态机** `AlertEngine(confirm_ticks, realert_minutes)`:纯类,`feed(samples) -> list[Event]`,每个指标独立维护:连续 `confirm_ticks` 次超限 → 告警事件(边沿触发);告警后恢复 → 恢复事件;持续异常超过 `realert_minutes` → 重报一次并重置计时。
- **巡检线程** `ResourceMonitor(settings, monitor).start()`:daemon 线程,循环 `sample → engine.feed → 逐事件调 monitor.resource_alert / resource_recovered`;单轮任何异常记本地日志后继续,线程永不退出。

### 业务埋点(对现有文件的修改)

- `RagPipeline.__init__(..., monitor: Monitor | None = None)`;`ingest()` 成功路径在 `self._gen += 1` 后调 `document_ingested`,整个流程包 try/except 失败时调 `document_ingest_failed` 后 re-raise;`delete()` 成功后调 `document_deleted`。
- `ChatClient / EmbeddingClient.__init__(..., monitor=None)`;在重试耗尽与不可重试两个 `raise NannyError` 分支前调 `api_failed("chat"|"embedding", model, str(e))`。
- `main.py`:webhook 非空才构造 `FeishuClient`;构造 `Monitor` 并注入上述三处;`service_started()` → `ResourceMonitor(...).start()` → `atexit.register(monitor.service_stopped)` → `app.launch`(launch 阻塞,退出后 atexit 发停止通知)。

## 6. 错误处理

- 飞书未配置:Monitor 纯本地日志,无飞书线程;
- 飞书发送失败/频控:本地 WARNING 一条,事件不丢(本地已落盘),不重试;
- 巡检异常(如 /proc 不可读):记本地后下一轮继续;
- 通知代码自身 bug:事件方法内吞掉,业务无感;
- `kill -9` 场景 atexit 不会触发,停止通知可能缺失——已知局限,记录于 README。

## 7. 测试策略(tests/,全部离线)

- `test_feishu.py`:stub `urllib.request.urlopen` —— 卡片 JSON 结构与颜色映射、加签 payload 正确、HTTPError/非 0 code/超时返回 False;
- `test_monitor.py`:`tmp_path` 下日志文件创建与格式、notifier=None 仅本地、事件方法异常不上抛(fake notifier 抛错验证);
- `test_resources.py`:构造测量值序列喂 `AlertEngine` —— 连续 N-1 次不告警、第 N 次告警、恢复事件、冷却重报;fake monitor 断言 `resource_alert/recovered` 调用;
- 既有 9 个测试文件不改动、保持全绿(新构造参数均有默认值)。

## 8. 依赖与文档

- `requirements.txt` 新增 `psutil`;`pynvml` 以注释形式列为可选(未安装自动降级,不进默认依赖);
- `.env.example` 追加上表配置项注释模板;
- README:「规划中」列表更新,新增"日志监控与飞书通知"一节:自定义机器人创建步骤(群设置 → 群机器人 → 添加自定义机器人 → 取 webhook 地址,可选加签)、配置示例、本地日志位置、阈值说明、kill -9 局限。

## 9. 风险与备注

- 飞书自定义机器人有发送频率限制(约 100 条/分钟):事件稀疏 + 巡检边沿触发,正常不会触达;触达时记本地 WARNING;
- 加签 timestamp 有效期约 1 小时,发送时实时生成,无时钟漂移问题(服务器 NTP 正常前提下);
- `psutil.cpu_percent(interval=None)` 首次调用返回 0,首轮流只做基线即为此规避;
- GPU 监控仅覆盖 NVIDIA(pynvml);无卡/未安装时该项静默缺席;
- 本设计不引入消息队列、APScheduler 等新组件,巡检线程随主进程退出(daemon)。
