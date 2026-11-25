"""Scoped Docs.aquery → PaperAgent Ask response fields."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from paperqa import Docs, Settings

from app.engines.paperqa2.citation_rewrite import rewrite_answer_to_index_cites
from app.engines.paperqa2.constants import PINNED_PAPER_QA_VERSION
from app.engines.paperqa2.mapper import contexts_to_evidence, evidence_to_citation_dicts
from app.engines.paperqa2.scope import assert_docs_scoped, project_docs, rebuild_scoped_index
from app.engines.paperqa2.types import EvidenceItem


class AskScopeError(RuntimeError):
    """Docs scope or answer contexts escaped allowed paper_ids."""


@dataclass
class AskResult:
    answer: str
    citations: list[dict[str, Any]]
    evidence: list[EvidenceItem]
    hit_count: int
    engine: str = "paperqa2"
    engine_version: str = PINNED_PAPER_QA_VERSION
    raw_answer: str = ""
    formatted_answer: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence"] = [e.to_dict() if hasattr(e, "to_dict") else e for e in self.evidence]
        return d


async def aquery_scoped(
    docs: Docs,
    question: str,
    *,
    settings: Settings,
    paper_ids: Sequence[str],
) -> AskResult:
    """Run ``Docs.aquery`` on a hard-scoped projection of ``paper_ids``."""
    allowed = {str(x) for x in paper_ids}
    if not allowed:
        raise AskScopeError("paper_ids must be non-empty")

    scoped = project_docs(docs, allowed)
    await rebuild_scoped_index(scoped)
    report = assert_docs_scoped(scoped, allowed)
    if not report.ok:
        raise AskScopeError(
            f"Scoped Docs leaked before aquery: docs={report.leaks_docs} "
            f"texts={report.leaks_texts} index={report.leaks_index}"
        )
    if not scoped.docs:
        return AskResult(
            answer="未在已索引资料中检索到相关内容，无法回答。",
            citations=[],
            evidence=[],
            hit_count=0,
            meta={"reason": "empty_scoped_docs"},
        )

    session = await scoped.aquery(question, settings=settings)
    evidence = contexts_to_evidence(session)
    leaked = [e for e in evidence if e.paper_id not in allowed]
    if leaked:
        raise AskScopeError(
            f"aquery contexts leaked foreign paper_ids: "
            f"{sorted({e.paper_id for e in leaked})}"
        )

    raw = (session.raw_answer or "").strip()
    # Prefer rewriting raw pqac-… cites → [n] for frontend click-to-open.
    # Fallback to PaperQA display answer if raw is empty.
    if raw:
        answer, cite_audit = rewrite_answer_to_index_cites(raw, evidence)
    else:
        answer = (session.answer or session.formatted_answer or "").strip()
        cite_audit = {"coverage_ok": False, "reason": "empty_raw_answer"}
    if not answer:
        answer = "未在已索引资料中检索到相关内容，无法回答。"

    return AskResult(
        answer=answer,
        citations=evidence_to_citation_dicts(evidence),
        evidence=evidence,
        hit_count=len(evidence),
        raw_answer=raw,
        formatted_answer=session.formatted_answer or "",
        meta={
            "session_id": str(session.id),
            "has_successful_answer": session.has_successful_answer,
            "allowed_paper_ids": sorted(allowed),
            "citation_audit": cite_audit,
            "pqa_display_answer": (session.answer or "").strip(),
        },
    )
