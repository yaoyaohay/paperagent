"""Research Query Engine — natural-language ask + rule Query Router.

Selected papers → question → intent → deterministic tool, else Evidence RAG.

V1 intents / tools:
  dataset_intersection — set ops on datasets
  commonality          — shared datasets + task/method overlap
  citation             — reserved (not implemented)
  compare_hint         — prefer Compare; may fall through to RAG
  open_qa / unknown    — hybrid retrieve + LLM + citations (when rag_runner set)
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Sequence

from app.domain.models import Paper

# Canonicalize common HSI aliases for intersection
_DS_NORM: dict[str, str] = {
    "pu": "PaviaU",
    "paviau": "PaviaU",
    "pavia u": "PaviaU",
    "pavia university": "PaviaU",
    "sa": "Salinas",
    "sas": "Salinas",
    "salinas": "Salinas",
    "salinas valley": "Salinas",
    "ip": "IP",
    "indian pines": "IP",
    "ksc": "KSC",
    "kennedy space center": "KSC",
    "houston": "Houston",
    "houston2013": "Houston",
    "houston2018": "Houston",
    "honghu": "HongHu",
    "hong hu": "HongHu",
    "whu-hi": "WHU-Hi",
    "hanchuan": "HanChuan",
    "han chuan": "HanChuan",
}

EXAMPLE_QUESTIONS = [
    "这几篇论文有什么共同点？",
    "这几篇共同用了哪些数据集？",
    "哪篇的主实验结果更高？",
    "各篇方法的核心创新是什么？",
]


def normalize_dataset(name: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return ""
    key = re.sub(r"\s+", " ", raw.lower())
    return _DS_NORM.get(key, raw)


def paper_datasets(paper: Paper) -> list[str]:
    meta = paper.meta or {}
    raw = list(meta.get("datasets") or [])
    facts = meta.get("facts") or {}
    if isinstance(facts, dict) and facts.get("datasets"):
        raw = list(facts.get("datasets") or raw)
    out: list[str] = []
    seen: set[str] = set()
    for d in raw:
        n = normalize_dataset(str(d))
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def short_label(paper: Paper) -> str:
    meta = paper.meta or {}
    return str(meta.get("short_name") or paper.title or paper.filename)


# --- Query Router (rules first; LLM router later) ---

_DATASET_INTENT = re.compile(
    r"数据\s*集|dataset|共用\s*数据|共同\s*使用|哪些\s*论文\s*用|"
    r"用了.*(Houston|Pavia|Salinas|HongHu|IP|KSC)|"
    r"intersection|overlap|共享\s*数据|仅.*单篇|只被",
    re.I,
)
_COMMON_INTENT = re.compile(
    r"共同\s*点|有什么\s*共同|相同\s*之?处|共同\s*之处|overlap|"
    r"in\s+common|what\s+do\s+.+share|共同点",
    re.I,
)
_CITATION_INTENT = re.compile(
    r"引用|参考文献|citation|reference|共同\s*引用|谁引用",
    re.I,
)
_COMPARE_HINT = re.compile(
    r"比较|对比|创新点|backbone|方法结构|limitation|优缺点",
    re.I,
)


def detect_intent(question: str) -> str:
    """Rule router: map free-form question → tool intent."""
    q = (question or "").strip()
    if not q:
        return "unknown"
    # More specific intents first
    if _CITATION_INTENT.search(q):
        return "citation"
    if _DATASET_INTENT.search(q):
        return "dataset_intersection"
    if _COMMON_INTENT.search(q):
        return "commonality"
    if _COMPARE_HINT.search(q):
        return "compare_hint"
    return "unknown"


def _main_oa_summary(meta: dict[str, Any]) -> str:
    facts = meta.get("facts") if isinstance(meta.get("facts"), dict) else {}
    results = facts.get("results") or []
    main = next((r for r in results if r.get("role") == "main"), None)
    if not main:
        return ""
    values = main.get("values") or []
    if not values:
        return ""
    bits = []
    for v in values[:4]:
        ds = v.get("dataset") or ""
        val = v.get("value")
        unit = v.get("unit") or "%"
        if val is None:
            continue
        bits.append(f"{ds} {val}{unit}".strip())
    return " · ".join(bits)


def enrich_per_paper_rows(papers: Sequence[Paper]) -> list[dict[str, Any]]:
    """Paper Knowledge Layer row for Ask / tools (structured, not free text)."""
    rows = []
    for p in papers:
        meta = p.meta or {}
        facts = meta.get("facts") if isinstance(meta.get("facts"), dict) else {}
        params = facts.get("params") if isinstance(facts.get("params"), dict) else {}
        protocol = (
            facts.get("train_protocol")
            if isinstance(facts.get("train_protocol"), dict)
            else {}
        )
        rows.append(
            {
                "paper_id": p.id,
                "short_name": short_label(p),
                "filename": p.filename,
                "year": meta.get("year") or "",
                "task": meta.get("task") or "",
                "method": meta.get("method") or "",
                "datasets": paper_datasets(p),
                "main_oa": _main_oa_summary(meta),
                "params_m": params.get("params_m"),
                "train_samples_per_class": protocol.get("samples_per_class"),
                "chunk_count": p.chunk_count,
                "status": p.status,
            }
        )
    return rows


def _per_paper_rows(papers: Sequence[Paper]) -> list[dict[str, Any]]:
    return enrich_per_paper_rows(papers)


def dataset_intersection_query(papers: Sequence[Paper]) -> dict[str, Any]:
    """Tool: dataset coverage / intersection over selected papers."""
    if len(papers) < 2:
        raise ValueError("请至少选择 2 篇论文再查询")

    per_paper = _per_paper_rows(papers)
    sets = [set(r["datasets"]) for r in per_paper]
    coverage: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in per_paper:
        for d in r["datasets"]:
            coverage[d].append(
                {"paper_id": r["paper_id"], "short_name": r["short_name"]}
            )

    shared = sorted(set.intersection(*sets)) if sets else []
    partial = sorted(
        d
        for d, users in coverage.items()
        if 1 < len(users) < len(papers) and d not in shared
    )
    only_one = sorted(d for d, users in coverage.items() if len(users) == 1)
    names = [r["short_name"] for r in per_paper]

    if shared:
        answer = (
            f"在已选的 {len(papers)} 篇（{' · '.join(names)}）中，"
            f"共同使用的数据集为：{', '.join(shared)}。"
        )
    else:
        answer = f"在已选的 {len(papers)} 篇中，没有被全部论文共同使用的数据集。"
    if partial:
        answer += f" 部分重叠（≥2 篇）：{', '.join(partial)}。"
    if only_one:
        answer += f" 仅单篇使用：{', '.join(only_one)}。"

    return {
        "intent": "dataset_intersection",
        "tool": "dataset_intersection",
        "answer": answer,
        "shared_datasets": shared,
        "partial_datasets": partial,
        "singleton_datasets": only_one,
        "per_paper": per_paper,
        "coverage": {
            d: list(users) for d, users in sorted(coverage.items())
        },
        "source": "paper.meta.datasets / facts.datasets",
        "needs_llm": False,
    }


def commonality_query(papers: Sequence[Paper]) -> dict[str, Any]:
    """Tool: structured commonalities (datasets + task/method), not free RAG."""
    if len(papers) < 2:
        raise ValueError("请至少选择 2 篇论文再查询")

    ds_result = dataset_intersection_query(papers)
    per_paper = ds_result["per_paper"]
    n = len(papers)

    tasks = [r["task"] for r in per_paper if r.get("task")]
    methods = [r["method"] for r in per_paper if r.get("method")]
    task_counts = Counter(tasks)
    method_counts = Counter(methods)
    shared_tasks = sorted(t for t, c in task_counts.items() if c == n)
    shared_methods = sorted(m for m, c in method_counts.items() if c == n)

    bits: list[str] = []
    shared_ds = ds_result.get("shared_datasets") or []
    if shared_ds:
        bits.append(f"共同数据集：{', '.join(shared_ds)}")
    elif ds_result.get("partial_datasets"):
        bits.append(
            f"无全集交集；部分重叠数据集：{', '.join(ds_result['partial_datasets'])}"
        )
    if shared_tasks:
        bits.append(f"共同任务标注：{', '.join(shared_tasks)}")
    if shared_methods:
        bits.append(f"共同方法族标注：{', '.join(shared_methods)}")

    names = [r["short_name"] for r in per_paper]
    if bits:
        answer = (
            f"在已选的 {n} 篇（{' · '.join(names)}）中，结构化共同点如下。"
            + " ".join(bits)
            + "。"
        )
    else:
        answer = (
            f"在已选的 {n} 篇中，基于当前元数据未找到明确的任务/方法/数据集全集交集。"
            "可再问「共同用了哪些数据集？」查看覆盖详情。"
        )

    return {
        "intent": "commonality",
        "tool": "commonality",
        "answer": answer,
        "shared_datasets": shared_ds,
        "partial_datasets": ds_result.get("partial_datasets") or [],
        "singleton_datasets": ds_result.get("singleton_datasets") or [],
        "shared_tasks": shared_tasks,
        "shared_methods": shared_methods,
        "per_paper": per_paper,
        "coverage": ds_result.get("coverage") or {},
        "source": "paper.meta (datasets / task / method)",
        "needs_llm": False,
    }


def _unsupported(
    papers: Sequence[Paper],
    *,
    intent: str,
    answer: str,
    suggestions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "tool": None,
        "answer": answer,
        "shared_datasets": [],
        "per_paper": _per_paper_rows(papers),
        "needs_llm": False,
        "suggestions": suggestions or list(EXAMPLE_QUESTIONS),
    }


def run_research_query(
    papers: Sequence[Paper],
    question: str,
    *,
    rag_runner: Any | None = None,
) -> dict[str, Any]:
    """Router entry: question → intent → tool / open RAG.

    Deterministic tools first. Unrouted questions optionally fall through to
    ``rag_runner(papers, question)`` (Evidence-grounded LLM QA).
    """
    q = (question or "").strip()
    intent = detect_intent(q)

    if intent == "dataset_intersection":
        result = dataset_intersection_query(papers)
        result["question"] = q
        result["router"] = "rules"
        return result

    if intent == "commonality":
        result = commonality_query(papers)
        result["question"] = q
        result["router"] = "rules"
        return result

    if intent == "citation":
        out = _unsupported(
            papers,
            intent="citation",
            answer=(
                "「引用/共同引用」查询尚未接入（需要 References 抽取）。"
                "当前可先问数据集、共同点，或用自然语言提问走 Evidence 问答；"
                "完整对比请用「生成对比报告」。"
            ),
        )
        out["question"] = q
        out["router"] = "rules"
        return out

    if intent == "compare_hint":
        # Prefer Compare for structured multi-dim tables; still allow RAG fallback.
        if rag_runner is not None:
            result = rag_runner(papers, q)
            result["question"] = q
            result["router"] = "rules+rag"
            result["hint"] = "如需完整多维对照表，请使用「生成对比报告」。"
            return result
        out = _unsupported(
            papers,
            intent="compare_hint",
            answer=(
                "这类「比较创新点 / Backbone」更适合走固定对比报告："
                "勾选维度后点击「生成对比报告」。"
                "也可直接用自然语言提问，系统会基于 Evidence 回答。"
            ),
            suggestions=[
                "这几篇论文有什么共同点？",
                "这几篇共同用了哪些数据集？",
                "哪篇的主实验结果更高？",
            ],
        )
        out["question"] = q
        out["router"] = "rules"
        return out

    # unknown / open questions → Natural Query RAG when wired
    if rag_runner is not None:
        result = rag_runner(papers, q)
        result["question"] = q
        result["router"] = "rules+rag"
        return result

    out = _unsupported(
        papers,
        intent="unknown",
        answer=(
            "暂时无法路由该问题到确定性工具，且未启用 Evidence 问答。"
            "请换一种问法，或使用下方示例；方法细节比较请生成对比报告。"
        ),
    )
    out["question"] = q
    out["router"] = "rules"
    return out
