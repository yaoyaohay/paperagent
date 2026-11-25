"""Open-question RAG for Research Query (selected papers → retrieve → LLM + cites).

Default engine is PaperQA2 (``Docs.aquery``). Set ``PAPERAGENT_ENGINE=legacy``
(or ``PAPERAGENT_ASK_ENGINE=legacy``) to use FAISS+BGE. PaperQA2 failures are
not silently swapped to legacy.
"""

from __future__ import annotations

from typing import Any, Sequence

from app.domain.models import Paper
from app.rag.qa import PaperQA
from app.rag.retriever import Retriever
from app.services.paper_facts import format_facts_block
from app.services.research_query import enrich_per_paper_rows
from app.utils.config import resolve_ask_engine

_SUGGESTIONS = [
    "这几篇论文有什么共同点？",
    "这几篇共同用了哪些数据集？",
    "各篇的主要实验指标是多少？",
]


def run_open_qa(
    papers: Sequence[Paper],
    question: str,
    *,
    retriever: Retriever,
    llm: Any,
    top_k: int = 8,
    user_id: int | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    """Grounded QA over selected paper_ids.

    ``engine`` overrides ``PAPERAGENT_ENGINE`` when provided (tests / dual eval).
    """
    mode = resolve_ask_engine(engine)
    # paperqa2 and dual both use PaperQA2 only — no silent legacy fallback.
    if mode in {"paperqa2", "dual"}:
        if user_id is None:
            raise ValueError("user_id is required for PaperQA2 Ask")
        try:
            out = _run_open_qa_paperqa2(papers, question, user_id=int(user_id))
            out["engine"] = "paperqa2"
            if mode == "dual":
                out["engine_mode"] = "dual"
            return out
        except Exception as exc:  # noqa: BLE001
            print(
                f"[PaperAgent][Ask] engine=paperqa2 FAILED (no legacy fallback): {exc}",
                flush=True,
            )
            raise
    return _run_open_qa_legacy(
        papers, question, retriever=retriever, llm=llm, top_k=top_k
    )


def _run_open_qa_legacy(
    papers: Sequence[Paper],
    question: str,
    *,
    retriever: Retriever,
    llm: Any,
    top_k: int = 8,
) -> dict[str, Any]:
    q = (question or "").strip()
    paper_ids = [p.id for p in papers]
    facts_map: dict[str, Any] = {}
    for p in papers:
        facts = (p.meta or {}).get("facts")
        if not facts:
            continue
        facts_map[(p.meta or {}).get("short_name") or p.filename] = facts
        facts_map[p.filename] = facts

    qa = PaperQA(retriever=retriever, llm=llm)
    facts_block = format_facts_block(facts_map) if facts_map else ""
    ans = qa.ask(
        q,
        top_k=top_k,
        paper_ids=paper_ids,
        facts_block=facts_block or None,
    )
    return {
        "intent": "open_qa",
        "tool": "rag_qa",
        "answer": ans.answer,
        "citations": [c.to_dict() for c in ans.citations],
        "hit_count": len(ans.hits),
        "per_paper": enrich_per_paper_rows(papers),
        "needs_llm": True,
        "engine": "legacy",
        "source": "hybrid_retrieve + LLM (Evidence Grounding)",
        "suggestions": list(_SUGGESTIONS),
    }


def _run_open_qa_paperqa2(
    papers: Sequence[Paper],
    question: str,
    *,
    user_id: int,
) -> dict[str, Any]:
    from app.engines.paperqa2.async_utils import run_sync
    from app.engines.paperqa2.interface import get_paperqa2_engine
    from app.services.library import get_library

    q = (question or "").strip()
    paper_ids = [p.id for p in papers]
    if not paper_ids:
        raise ValueError("paper_ids must be non-empty")

    # Ownership already checked by library.ensure_ready; warm PQA cache
    library = get_library(user_id)
    library.ensure_paperqa2_ready(paper_ids)

    engine = get_paperqa2_engine(user_id, reset=False)
    # Real Ask needs summary + answer LLMs (DeepSeek from model_configs)
    engine.bind_from_model_configs(role="compare", evidence_skip_summary=False)
    print(
        f"[PaperAgent][Ask] engine=paperqa2 user_id={user_id} "
        f"paper_ids={paper_ids} q={q[:80]!r}",
        flush=True,
    )
    try:
        result = run_sync(engine.aquery_papers(q, paper_ids=paper_ids))
    except Exception as exc:  # noqa: BLE001
        print(f"[PaperAgent][Ask] ERROR paperqa2: {exc}", flush=True)
        raise

    evidence_rows = [e.to_dict() for e in result.evidence]
    meta = dict(result.meta or {})
    meta.setdefault("raw_answer", result.raw_answer or "")
    cite_audit = meta.get("citation_audit") or {}
    print(
        f"[PaperAgent][Ask] done hits={result.hit_count} "
        f"answer_chars={len(result.answer or '')} "
        f"coverage_ok={cite_audit.get('coverage_ok')} "
        f"evidence_papers={sorted({e.paper_id for e in result.evidence})}",
        flush=True,
    )
    return {
        "intent": "open_qa",
        "tool": "rag_qa",
        "answer": result.answer,
        "citations": result.citations,
        "hit_count": result.hit_count,
        "per_paper": enrich_per_paper_rows(papers),
        "needs_llm": True,
        "engine": "paperqa2",
        "engine_version": result.engine_version,
        "source": "paperqa2 Docs.aquery (scoped)",
        "evidence": evidence_rows,
        "suggestions": list(_SUGGESTIONS),
        "meta": meta,
        "raw_answer": result.raw_answer or "",
    }
