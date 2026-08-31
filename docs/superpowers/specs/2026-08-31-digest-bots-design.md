# 202保姆 — 资讯机器人设计(论文周报 + 科技日报)

日期:2026-08-31
状态:已与用户确认方案与设计,待审阅
前置:复用 2026-08-30-monitoring-feishu-design.md 已交付的 FeishuClient / Monitor / daemon 线程模式

## 1. 背景与目标

RAG 问答与日志监控已上线。本期新增两个飞书资讯机器人:

1. **论文机器人**:每周二 09:00 抓取 arxiv 近 7 天 AI 安全相关论文,列标题、摘要、链接,LLM 汇总后推送;
2. **新闻机器人**:每天 09:00 抓取 20 条国内外热门科技新闻,LLM 汇总后推送。

数据源实测结论(2026-08-31,本服务器):
- arxiv 官方 API(https://export.arxiv.org)**可达但限流敏感**(实测触发 "Rate exceeded"),需重试退避;
- Hacker News Algolia API ✅;Solidot RSS ✅(裸 UA 被 403,**必须带浏览器 User-Agent**);The Verge / TechCrunch RSS ✅;
- Telegram(t.me/s)❌ 本服务器网络不可达;Twitter/X ❌ 无免费 API。二者写入已知局限,不做。

成功标准:
1. 配好两个 webhook 后,把发送时间设为几分钟后,群内收到论文周报(综述卡 + 论文卡,标题可点击)与新闻日报(综述 + 20 条链接)卡;
2. 服务重启不重复推送同一期(状态文件记录);
3. 单新闻源失败不拖垮整期;arxiv/LLM 失败降级为纯列表或跳过本期;RAG 问答业务完全不受影响;
4. `conda run -n nanny python -m pytest -v` 全绿(离线)。

## 2. 已确认的决策

| 决策点 | 结论 |
|---|---|
| 定时机制 | 应用内 daemon 定时线程(复用 ResourceMonitor 模式),零新依赖;错过的最近一期在启动时补发 |
| 论文节奏 | **每天增量抓取**(默认 06:00,窗口近 2 天,URL 去重累积到 data/arxiv_store.json),**周二 09:00 统一发送**本周累积并发完清空;停机超 1 天时启动自动拉宽抓取窗口(上限 7 天) |
| 论文口径 | 宽口径:类别(cs.AI/CL/CR/LG)+ 关键词(safety/alignment/robustness/jailbreak/red teaming/fairness/bias/guardrail/misuse/adversarial),均可配 |
| 新闻来源 | HN + Solidot + The Verge + TechCrunch(默认四源,可配);Telegram/Twitter 不可行 |
| 机器人 | 论文、新闻各建一个飞书自定义机器人,独立 webhook 配置 |
| LLM | 复用 ChatClient(glm-4-flash)做中文摘要与综述;失败降级不阻塞推送 |
| 依赖 | 零新依赖(urllib + xml.etree + json 标准库),否决 feedparser 路线 |

## 3. 架构

```
┌─────────────────────────────────────────────────────┐
│ main.py 组装:两个 FeishuClient + 两个 ScheduledTask │
│   (未配置对应 webhook 的任务不启动)                 │
├─────────────────────────────────────────────────────┤
│ nanny/scheduler.py     通用定时器:                  │
│   next_run 纯函数 + daemon 线程 + 状态文件/补发     │
├───────────────────────┬─────────────────────────────┤
│ nanny/arxiv_digest.py │ nanny/news_digest.py        │
│ 抓取→过滤→LLM→分卡  │ 四源抓取→去重混排→LLM→单卡│
├───────────────────────┴─────────────────────────────┤
│ nanny/webfetch.py  带浏览器 UA 的 GET + 退避重试    │
│ (复用)FeishuClient / ChatClient / Monitor           │
└─────────────────────────────────────────────────────┘
```

新增 4 个模块;业务(RAG)零改动。

## 4. 配置项(config.py 扩展)

| 环境变量 | 字段 | 默认 | 说明 |
|---|---|---|---|
| `ARXIV_WEBHOOK_URL` / `ARXIV_SECRET` | `arxiv_webhook_url` / `arxiv_secret` | 空 | 论文机器人;空 = 不启动论文任务 |
| `NEWS_WEBHOOK_URL` / `NEWS_SECRET` | `news_webhook_url` / `news_secret` | 空 | 新闻机器人;空 = 不启动新闻任务 |
| `ARXIV_WEEKDAY` | `arxiv_weekday` | 1 | 0=周一 … 6=周日(默认 1=周二) |
| `ARXIV_FETCH_TIME` | `arxiv_fetch_time` | `06:00` | 每天增量抓取时刻(HH:MM) |
| `ARXIV_SEND_TIME` | `arxiv_send_time` | `09:00` | 每周发送时刻(HH:MM),两者非法值启动即中文报错 |
| `ARXIV_CATEGORIES` | `arxiv_categories` | `cs.AI,cs.CL,cs.CR,cs.LG` | 逗号分隔 |
| `ARXIV_KEYWORDS` | `arxiv_keywords` | `safety,alignment,robustness,jailbreak,red teaming,fairness,bias,guardrail,misuse,adversarial` | 逗号分隔,标题/摘要小写子串匹配 |
| `ARXIV_MAX_PAPERS` | `arxiv_max_papers` | 20 | 每期上限,按提交时间倒序取 |
| `NEWS_SEND_TIME` | `news_send_time` | `09:00` | |
| `NEWS_MAX_ITEMS` | `news_max_items` | 20 | |
| `NEWS_SOURCES` | `news_sources` | `hn,solidot,verge,techcrunch` | 逗号分隔,未知源名启动即中文报错 |

## 5. 模块设计

### webfetch.py

`fetch_text(url: str, timeout: float = 15.0, retries: int = 3) -> str`

- 统一带浏览器 User-Agent(Solidot 403 的教训),`urllib.request`,任何异常(HTTP 错误、"Rate exceeded" 响应体、网络错误)按 2/4/8 秒指数退避重试,最终失败抛 `NannyError`(中文)。
- 测试通过注入 `urlopen` 打桩。

### scheduler.py

- `parse_hhmm(text: str) -> tuple[int, int]`:"09:00" → (9, 0);格式非法抛 NannyError。
- `next_run_daily(now, hh, mm) -> datetime`:今天 hh:mm 未过取今天,已过取明天(纯函数)。
- `next_run_weekly(now, weekday, hh, mm) -> datetime`:本周指定日未过取本周,已过取下周(纯函数)。
- `TaskState(state_path: Path)`:读写 `data/digest_state.json`(JSON: `{task_name: last_sent_iso}`),`get(name) -> str | None`、`set(name, now)` 原子写(临时文件替换)。
- `ScheduledTask(name, next_time_fn, run_fn, state, monitor)`:
  - `start()` 起 daemon 线程:**启动补发**——若 `last_sent` 缺失或早于"最近一个已过去的应发时刻",立即执行一次 `run_fn`;
  - 循环:sleep 到 `next_time_fn(now)` → 执行 `run_fn` → 无异常则 `state.set(name, now)`;异常记 `monitor.note`,60 秒后再重算下次时间(避免死循环);
  - 补发也会更新 last_sent,不会反复补。

### arxiv_digest.py

- `Paper` dataclass:`title, url, abstract, published(datetime)`。
- `PaperStore(path: Path)`:读写 `data/arxiv_store.json`(累积论文列表 + `last_fetch` 时间戳),`add(papers) -> int`(按 URL 去重追加,返回新增数)、`take(max_n) -> list[Paper]`(按 published 倒序取前 N 并清空)、`days_since_fetch(now) -> float | None`;原子写(临时文件替换)。
- `build_query(categories, since, until) -> str`:`(cat:cs.AI OR …) AND (all:"safety" OR …) AND submittedDate:[YYYYMMDDHHMM TO YYYYMMDDHHMM]`——关键词进 API 查询预筛(否则 4 类一周数千篇拉不完)。
- `parse_atom(xml_text) -> list[Paper]`:`xml.etree` 解析 entry 的 title / link@href / summary / published。
- `filter_papers(papers, keywords, since, max_papers) -> list[Paper]` 纯函数:`published` 在窗口内 且 标题+摘要小写含任一关键词(API 的 all: 会匹配作者等元数据,本地按 title+abstract 复核),按 published 倒序取前 N。
- `summarize(papers, chat) -> tuple[list[str | None], str | None]`:逐篇一句中文摘要(≤40 字,每 5 篇一次 LLM 调用,提示词要求按编号分行返回;单批解析失败该批置 None)+ 全部标题→3-5 句本周趋势综述;任何 LLM 失败不抛出,对应部分为 None。
- `fetch_daily(settings, chat=None, feishu=None, monitor=None) -> int`:抓取函数——窗口默认近 2 天(重叠一天防漏),若 `store.days_since_fetch(now)` 超过 1 天则拉宽到该天数(上限 7 天,超过 7 天按 7 天并记日志)→ webfetch 抓取 → parse → filter → `store.add`,返回新增数;抓取失败抛 NannyError(由调度器记日志,累积不丢)。供每日任务与 `__main__` 调用。
- `run_arxiv_digest(settings, chat, feishu, monitor) -> None`:**发送函数**——`store.take(arxiv_max_papers)` → summarize → 推送:
  - 0 篇:单卡"📚 AI 安全论文周报:本期未检索到相关论文";
  - N>0:综述卡(蓝,标题含期数与日期区间)+ 每 5 篇一张卡(蓝),每篇两行:`[标题](链接)` + 摘要句(无摘要则只标题);综述缺失则并入首卡说明。
- `if __name__ == "__main__"`:读 Settings 先 `fetch_daily` 再 `run_arxiv_digest`,便于手动验收。

### news_digest.py

- `NewsItem` dataclass:`title, url, source, score`。
- 内置源注册表(按 `news_sources` 选择启用):
  - `hn`:GET `https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30`(JSON:title、url、points;url 缺失用 `https://news.ycombinator.com/item?id=`)
  - `solidot` / `verge` / `techcrunch`:通用 RSS 2.0 / Atom 解析函数 `parse_feed(xml_text, source) -> list[NewsItem]`(channel/item 或 feed/entry 取 title、link),score=0
  - 各源 URL 常量;单源抓取异常 → `monitor.note` 后跳过。
- `normalize_url(url) -> str` 纯函数:去 query/fragment、去尾斜杠、https 归一,用于去重。
- `mix_news(items_by_source: dict[str, list[NewsItem]], total) -> list[NewsItem]` 纯函数:按 normalize_url 去重;各源按自身顺序(HN 已按 points 降序、RSS 按时间倒序)**轮转**各取一条直到凑满 total(国内外均衡)。
- `run_news_digest(settings, chat, feishu, monitor) -> None`:抓取 → mix → LLM 综述(20 条标题+来源 → 按主题归纳 3-5 句中文;失败省略)→ 单卡(蓝):`📰 科技日报 YYYY-MM-DD`,综述 + 每条 `[标题](链接)|来源`;所有源都失败 → 仅记日志不发卡。
- `if __name__ == "__main__"`:同上,便于手动验收。

### main.py 组装

在现有监控组装之后:两个 webhook 各建一个 `FeishuClient`;论文机器人注册两个任务——每日 `ScheduledTask("arxiv-fetch", …daily(fetch_time)…, fetch_daily(…))` 与每周 `ScheduledTask("arxiv-send", …weekly(weekday, send_time)…, run_arxiv_digest(…))`(共用同一个 `PaperStore`);新闻机器人注册 `ScheduledTask("news", …daily…, run_news_digest(…))`。共享现有 `chat` 与 `monitor` 实例;webhook 为空的任务不构造不启动。补发判定对 fetch 任务同样生效(停机期间漏抓的由拉宽窗口兜底)。

## 6. 错误处理

- 任务线程内异常全部 `monitor.note` 记本地日志,不影响主进程与其他任务;
- arxiv 限流:webfetch 退避重试 3 次;仍失败 → 本期跳过(下周再发);
- LLM 摘要/综述失败:降级为无摘要纯列表推送,不阻塞;
- 单新闻源失败:跳过该源;全源失败:跳过本期;
- 补发只做最近错过的一期,补发后更新状态,不会连环补。

## 7. 测试策略(tests/,全部离线)

- `test_webfetch.py`:stub urlopen——UA 头携带、成功返回、退避重试(前两次失败第三次成功)、彻底失败抛 NannyError;
- `test_scheduler.py`:parse_hhmm 合法/非法;next_run_daily/weekly 今天未到/已过/跨周边界;TaskState 读写与原子性;补发判定与"补发只一次";
- `test_arxiv.py`:fixture Atom 解析;filter_papers(时间窗/关键词复核/上限);build_query 生成;PaperStore 增删去重与原子写、days_since_fetch;fetch_daily 打桩(常规 2 天窗口/停机拉宽/上限 7 天);run_arxiv_digest 打桩端到端(多卡推送、0 篇卡、LLM 失败降级、发送后清空存储);
- `test_news.py`:RSS 2.0 / Atom / HN JSON fixture 解析;normalize_url 去重;mix_news 轮转与凑满;单源失败跳过;run_news_digest 打桩端到端;
- 既有 87 个测试保持全绿(新构造参数默认值、业务零改动)。

## 8. 依赖与文档

- 零新依赖;`requirements.txt` 不变;
- `.env.example` 追加上表配置注释;README 新增「论文周报与科技日报」一节:两个机器人的创建、配置示例、手动验收方式(`python -m nanny.arxiv_digest`)、已知局限(Telegram/Twitter 不可行原因、arxiv 限流策略、补发语义)。

## 9. 风险与备注

- arxiv `all:` 字段会匹配作者/注释等元数据,靠本地 title+abstract 复核兜底,仍可能有少量误召回——宽口径是用户确认的取舍;
- 每日累积依赖服务常驻:停机期间漏抓的论文在下次启动时按"距上次抓取天数"拉宽窗口补抓(上限 7 天,更早的放弃并记日志);周二发送若停机错过,由启动补发兜底;
- HN "front_page" 标签返回的是近期首页热度文,非严格"当日",对日报场景足够;
- 卡片 30KB 上限:20 篇×(标题+链接+40 字摘要)≈10KB,5 篇/卡分卡后有充分余量;
- 服务不常驻则定时任务不运行——补发机制兜住"偶尔重启",长期停机属于使用方式问题(README 说明);
- LLM 输出格式不稳定(编号分行)已按"解析失败置 None 降级"设计,不做重试。
