"""Prompt builders for grounded paper QA."""

from __future__ import annotations

from typing import Sequence

from app.database.results import RetrievalResult

SYSTEM_PROMPT = """You are PaperAgent, a research assistant for scientific papers.
Answer ONLY using the evidence passages provided by the user.
If the evidence is insufficient, say you cannot find enough information in the provided passages.
Do not invent datasets, metrics, or method details that are not in the evidence.
When you use a passage, cite it with bracket numbers like [1] or [2] that match the evidence ids.
Prefer concise, technical answers suitable for writing Related Work."""


def format_evidence(hits: Sequence[RetrievalResult]) -> str:
    blocks: list[str] = []
    for i, hit in enumerate(hits, start=1):
        meta = hit.record.metadata
        page = meta.page_start if meta.page_start is not None else "?"
        sec = meta.section_id + (f"/{meta.subsection}" if meta.subsection else "")
        header = (
            f"[{i}] source={meta.source} | section={sec} | "
            f"page={page} | score={hit.score:.3f}"
        )
        # Keep each evidence block bounded for context window
        text = hit.record.content.strip()
        if len(text) > 1200:
            text = text[:1200] + "..."
        blocks.append(f"{header}\n{text}")
    return "\n\n".join(blocks)


def build_messages(
    query: str,
    hits: Sequence[RetrievalResult],
    *,
    facts_block: str | None = None,
) -> list[dict[str, str]]:
    evidence = format_evidence(hits)
    facts = (facts_block or "").strip()
    facts_part = f"Structured Fact Bank (preferred for metrics/datasets):\n{facts}\n\n" if facts else ""
    user = (
        f"{facts_part}"
        "Evidence passages:\n"
        f"{evidence}\n\n"
        f"Question:\n{query}\n\n"
        "Requirements:\n"
        "- Answer only from the Fact Bank and evidence.\n"
        "- Cite supporting passages with [n].\n"
        "- If unsure, say so explicitly.\n"
        "- Prefer Fact Bank numbers when they conflict with vague prose.\n"
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


# --- Multi-paper analyst compare (narrative first, table appendix) ---

ANALYSIS_SECTIONS = [
    "研究动机",
    "核心方法差异",
    "实验结果解读",
    "优势与局限",
    "研究启发",
]

COMPARE_ANALYST_SYSTEM = """你是一位资深的高光谱图像（HSI）分类领域研究员，正在协助学生做 Related Work 与方法选型。

你的任务不是简单填表，而是基于【仅提供的证据段落】写出有洞察的对比分析。

硬性规则（违反即不合格）：
1. 只能使用证据中出现的信息；没有证据支撑的结论必须写“证据不足，无法判断”。
2. 禁止编造模块行为、数据集、数值指标、基线名称。
3. 每个关键论断后用 [n] 标注证据编号。
4. 使用清晰流畅的中文；必要术语可保留英文模块名。
5. 先给洞察叙事，再给结构化附录表格。

请严格输出 JSON（不要 markdown 代码块）。篇幅控制：优先写完 thesis → analysis → matrix → table；
detail / cross_summary 可选且宜短。若接近长度上限，宁可省略 detail，也要保证 JSON 完整可解析。

schema：
{
  "thesis": "1-2句核心观点：关键差异是什么、代表什么取舍",
  "analysis": {
    "研究动机": "对比分析（含 [n]）",
    "核心方法差异": "从设计思路/机制差异分析，不要只罗列模块名（含 [n]）",
    "实验结果解读": "有数字写数字；比较提升是局部还是全面；证据不足要说明（含 [n]）",
    "优势与局限": "分篇说明；局限若证据未写明，明确说未在证据中出现（含 [n]）",
    "研究启发": "对读者做方法选型/写 Related Work 的启发；勿空泛鸡汤"
  },
  "matrix": [
    {
      "dimension": "参数效率|局部空间建模|多尺度融合|精度|部署友好 等短标签",
      "leader": "<论文简称>",
      "reason": "一句话原因 + 关键数字，含 [n]"
    }
  ],
  "table": {
    "<维度名>": { "<论文简称>": "扫读用摘要 1-3 句，含 [n]" }
  },
  "detail": {
    "<维度名>": { "<论文简称>": "可选短备注，含 [n]" }
  },
  "cross_summary": {
    "<维度名>": "可选：该维度横向对比 2-4 句，含 [n]"
  }
}

matrix 写 3-6 行即可，必须有证据支撑；无法判断领先方的维度不要硬写。
论文 key 请用简称（如 HierarchicalMamba），字符串内勿使用未转义的英文双引号。
"""
