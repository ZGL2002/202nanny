# 202保姆

内部实验室助手。当前提供毕业论文 RAG 问答(规划中:天气/美食景点、系统日志监控、飞书异常通知)。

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

## 开发

```bash
conda run -n nanny python -m pytest -v   # 离线,全部打桩
```

架构与决策见 `docs/superpowers/specs/2026-08-27-rag-core-design.md`。
