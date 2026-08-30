import gradio as gr

from .models import Answer, pages_label
from .rag import RagPipeline


def format_answer(ans: Answer) -> str:
    if not ans.sources:
        return ans.text
    refs = []
    for s in ans.sources:
        unit = "段" if s.source.lower().endswith(".docx") else "页"
        version = f"({s.updated_at}版本)" if s.updated_at else ""
        refs.append(f"《{s.source}》{pages_label(s.pages, unit=unit)}{version}")
    return f"{ans.text}\n\n---\n📎 来源:{';'.join(refs)}"


def _history_pairs(history) -> list[tuple[str, str]]:
    """把 ChatInterface 的 history(dict 或 tuple 混合)转成 (问, 答) 对。"""
    pairs: list[tuple[str, str]] = []
    cur_q = None
    for m in history or []:
        if isinstance(m, dict):
            role, content = m.get("role"), m.get("content") or ""
        else:
            role, content = m[0], m[1]
        if role == "user":
            cur_q = content
        elif role == "assistant" and cur_q is not None:
            pairs.append((cur_q, content))
            cur_q = None
    return pairs


def build_app(pipeline: RagPipeline) -> gr.Blocks:
    def refresh_table():
        rows = [[s["source"], s["n_chunks"]] for s in pipeline.db.list_sources()]
        return rows if rows else [["(空)", 0]]

    with gr.Blocks(title="202保姆 · 论文知识库") as app:
        gr.Markdown("# 202保姆 · 毕业论文知识库")
        with gr.Tab("文档库"):
            files = gr.File(
                label="上传论文(PDF/Word,可多选)",
                file_types=[".pdf", ".docx"],
                file_count="multiple",
            )
            btn_ingest = gr.Button("入库", variant="primary")
            status = gr.Markdown()
            table = gr.Dataframe(headers=["文档", "块数"], interactive=False, label="已入库文档")
            del_name = gr.Textbox(label="要删除的文档名(从上表复制)")
            btn_del = gr.Button("删除该文档")

            def do_ingest(fs):
                if not fs:
                    return "请先选择文件。", refresh_table()
                lines = []
                for f in fs:
                    path = f.name if hasattr(f, "name") else str(f)
                    try:
                        r = pipeline.ingest(path)
                        lines.append(f"✅ {r.source}:切分为 {r.n_chunks} 块({r.n_chars} 字)")
                    except Exception as e:
                        lines.append(f"❌ {path}:{e}")
                return "\n\n".join(lines), refresh_table()

            def do_delete(name: str):
                name = name.strip()
                if not name:
                    return "请输入要删除的文档名。", refresh_table()
                ok = pipeline.delete(name)  # 走封装,同步失效答案缓存
                msg = f"✅ 已删除《{name}》" if ok else f"未找到《{name}》"
                return msg, refresh_table()

            btn_ingest.click(do_ingest, inputs=[files], outputs=[status, table])
            btn_del.click(do_delete, inputs=[del_name], outputs=[status, table])
            app.load(refresh_table, outputs=[table])

        with gr.Tab("问答"):
            gr.Markdown("针对已入库论文提问,回答自动附来源(文件名 + 页码/段号)。")

            def chat_fn(message: str, history):
                ans = pipeline.query(message, history=_history_pairs(history))
                return format_answer(ans)

            gr.ChatInterface(chat_fn, type="messages", title="论文问答")

    # 默认每个事件全局并发 1 会把所有提问串成一条队;放宽到配置值(默认 16)
    app.queue(default_concurrency_limit=pipeline.settings.concurrency)
    return app
