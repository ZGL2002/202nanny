# 202保姆 — RAG 核心设计

日期:2026-08-27
状态:已与用户确认方案 A,待审阅

## 1. 背景与目标

"202保姆"是面向内部实验室的助手 agent,远期规划包含:毕业论文 RAG 问答、天气/美食景点查询、实验室系统日志查看、异常时飞书通知。**本期只做 RAG 部分**:上传毕业论文(PDF/Word),切分入库,基于论文内容问答并给出出处。

成功标准:
1. `python main.py` 启动 Web 界面,实验室同学浏览器打开即可用;
2. 上传一篇 PDF 毕业论文,提示入库块数;
3. 针对论文内容提问,回答正确并附来源(文件名 + 页码);
4. 删除文档后,其内容不再被检索到;
5. `pytest` 全部通过(不依赖外网)。

## 2. 已确认的决策

| 决策点 | 结论 |
|---|---|
| LLM | 优先智谱 GLM API,客户端走 OpenAI 兼容协议,可切换任意兼容服务 |
| 交互形式 | Web 界面(Gradio) |
| Embedding | 阿里 DashScope OpenAI 兼容接口的千问系模型(默认 `text-embedding-v4`,模型名可配置) |
| 文档格式 | PDF + Word(.docx) |
| 架构 | 方案 A:核心库 + Gradio 单体,逻辑与界面解耦 |
| RAG→agent 演进 | 第一期为固定 RAG 流水线(检索步骤写死,LLM 无工具决策权);下一期再加 GLM function calling 循环 + 工具注册表,`RagPipeline.query` 注册为首个工具(天气/日志/飞书后续并列追加) |

## 3. 架构

RAG 能力做成独立 Python 包 `nanny/`,Gradio 界面直接 import。未来 agent 层(工具调用)、API 层(FastAPI)、飞书通知等均复用同一核心包,不改动核心。

```
┌──────────────┐
│  Gradio UI   │  nanny/ui.py(文档库管理 + 问答)
├──────────────┤
│ RagPipeline  │  nanny/rag.py(入库 / 问答两条流水线)
├──────┬───────┤
│parser│chunker│  文档解析与切分
├──────┴───────┤
│  vectordb    │  ChromaDB 本地持久化
│  embeddings  │  DashScope OpenAI 兼容
│  llm         │  智谱 GLM OpenAI 兼容
└──────────────┘
```

技术栈:Python 3.11(conda 环境 `nanny`)、gradio 5、chromadb、openai SDK、PyMuPDF、python-docx、python-dotenv、pytest。

不引入 LangChain/LlamaIndex(讨论后否决:抽象重、排错成本高,自写流水线更透明)。

## 4. 目录结构

```
202nanny/
├── nanny/
│   ├── __init__.py
│   ├── config.py      # Settings:从 .env 加载全部配置
│   ├── llm.py         # ChatClient:OpenAI 兼容聊天
│   ├── embeddings.py  # EmbeddingClient:批量向量化 + 限流重试
│   ├── parser.py      # PDF/Word → 按页文本段
│   ├── chunker.py     # 中文感知切分,块带页码出处
│   ├── vectordb.py    # Chroma 封装:增/查/按文档删/来源列表
│   ├── rag.py         # RagPipeline:ingest() / query()
│   └── ui.py          # Gradio 界面
├── tests/
│   ├── test_chunker.py
│   ├── test_parser.py
│   ├── test_vectordb.py
│   └── test_rag.py
├── data/              # uploads/ 原稿 + chroma/ 索引(git 忽略)
├── docs/superpowers/specs/
├── main.py            # 启动入口
├── .env.example
├── .gitignore
└── requirements.txt
```

## 5. 模块设计

### config.py
`@dataclass Settings`,从 `.env` 加载(python-dotenv),字段:

- `llm_base_url`(默认 `https://open.bigmodel.cn/api/paas/v4`)
- `llm_api_key`、`llm_model`(默认 `glm-4-flash`)
- `embedding_base_url`(默认 `https://dashscope.aliyuncs.com/compatible-mode/v1`)
- `embedding_api_key`、`embedding_model`(默认 `text-embedding-v4`)
- `embedding_dim`(默认 1024,建库时固定)
- `chunk_size`(字符数,默认 600)、`chunk_overlap`(默认 100)
- `top_k`(默认 5)、`data_dir`(默认 `./data`)

切分长度按字符计(中文约 1 字 ≈ 1 token),在文档中注明。缺 API key 时启动即报错并给中文提示。

### llm.py
`ChatClient(base_url, api_key, model)`,`chat(system, user) -> str`。openai SDK,设置超时,异常包装为带中文提示的 `NannyError`。

### embeddings.py
`EmbeddingClient(base_url, api_key, model, dim)`,`embed_texts(list[str]) -> list[list[float]]`。按批调用(批大小默认 10,DashScope 兼容接口限制),429/超时指数退避重试(最多 3 次)。

### parser.py
`parse(path) -> ParsedDoc { source: str, segments: list[Segment(text, page)] }`
- PDF:PyMuPDF 逐页提取,`page` 为页码(1 起);
- .docx:python-docx 提取段落(表格单元格文本拼接),无页码概念,连续段落合并为约 `chunk_size` 的段,`page` 记为该段序号(1 起),来源展示为"第 N 段";
- 扩展名不属于 .pdf/.docx → 报错;提取总文本为空(如扫描件)→ 报错"疑似扫描件,暂不支持 OCR"。

### chunker.py
`chunk_segments(segments, chunk_size, overlap) -> list[Chunk(text, pages, index)]`
把带页码的文本段串成流再切分,块元数据记录覆盖的页码区间;断点优先级:段落(`\n\n`)> 句子(`。!?;`)> 硬切。纯函数、无 IO。

### vectordb.py
`VectorDB(path, dim)`,Chroma 持久化客户端,collection `nanny_docs`:
- `add(chunks, vectors)`:存文本 + metadata `{source, pages, chunk_index}`
- `query(vector, k, where=None) -> list[(Chunk, distance)]`
- `delete_by_source(source)`
- `list_sources() -> list[{source, n_chunks}]`

该接口与具体后端解耦(本期 Chroma,后续可加 Milvus 实现切换)。

### rag.py
`RagPipeline(settings, 各客户端)`:
- `ingest(path) -> IngestReport {source, n_chunks, n_chars}`:先 `delete_by_source`(同名重复上传不产生重复块)→ 解析 → 切分 → 向量化 → 入库;
- `query(question, k, history=[]) -> Answer {text, sources: list[{source, pages}]}`:问题向量化 → 检索 top-k → 拼 prompt → LLM 生成。`sources` 为去重后的引用列表(文件名 + 页码/段号)。

系统提示词要点:实验室论文知识助手;仅依据检索到的内容回答;引用出处;检索内容不含答案时明确说不知道,不编造。

### ui.py
`gr.Blocks`,两个标签页:
1. **文档库**:多文件上传(拖拽)、入库按钮与结果反馈(每文件块数)、文档列表(来源 + 块数)、删除按钮;
2. **问答**:`gr.ChatInterface` 多轮对话,回答下方展示来源引用。

`main.py` 启动:`demo.launch(server_name="0.0.0.0", server_port=7860)`,供实验室内网访问。

## 6. 数据流

**入库**:上传 → 原稿存 `data/uploads/` → `parser` 按页提取 → `chunker` 切分(600 字/块、100 字重叠,带页码)→ `embeddings` 批量向量化 → `vectordb` 入库(`data/chroma/`)。

**问答**:提问 → 问题向量化 → Chroma top-5 → 去重排序拼 prompt → GLM 生成 → UI 展示回答 + 来源(文件名 + 页码)。

## 7. 错误处理

- API key 缺失:启动时即报错,提示需要配置哪几个变量;
- LLM/embedding 网络失败:中文报错并提示检查网络与 key;embedding 限流自动重试;
- 上传类型不支持 / 解析为空(扫描件):拒绝入库并给出原因;
- 重复上传同名文件:先删旧块再入新,不重复;
- 问答时库为空:直接提示先上传文档。

## 8. 测试策略

- 单测:chunker(空文本、超长段、重叠正确性、页码区间)、parser(样例 PDF/docx,fixture 文件)、vectordb(临时目录:增/查/删/列表,embedding 向量用固定随机数打桩)、rag(prompt 拼装与来源去重,LLM/embedding 打桩);
- 所有外部 API 调用打桩,`pytest` 离线全绿;
- 端到端验收:配置真实 key 后按第 1 节成功标准手工过一遍。

## 9. 未来拓展(本期不做,仅保证不挡路)

- 向量库迁移:实现同一 `VectorDB` 接口的 Milvus 版本(Milvus Lite 起步,可平滑升级 docker 独立部署);因 `data/uploads/` 保留原稿,迁移时从原稿重新入库即可,无需重新收集论文;
- 工具化:`RagPipeline.query` 作为 agent 工具注册(天气、美食景点同理);
- API 层:FastAPI 包裹核心包;
- 日志监控 + 飞书通知:独立定时任务模块,与 RAG 并列;
- 检索增强:rerank、按论文元数据(作者/年份)过滤、OCR 扫描件支持。

## 10. 风险与备注

- 千问 embedding 具体模型名以 DashScope 控制台为准(`text-embedding-v4` 或 `qwen3-embedding` 系列),`.env` 改名即可切换,维度需与 `embedding_dim` 一致;
- Chroma collection 维度建库时固定,换 embedding 模型需清空 `data/` 重建;
- 系统 Python 3.14 过新,统一使用 conda `nanny` 环境(3.11)。
