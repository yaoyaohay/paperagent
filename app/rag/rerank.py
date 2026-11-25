"""Lightweight rule-based rerank for evidence quality (no extra model)."""

from __future__ import annotations

import re
from typing import Sequence

from app.database.results import RetrievalResult

_NUMERIC_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*%|\bOA\b|\bAA\b|\bKappa\b|\bF1\b|\baccuracy\b|\bmIoU\b)",
    re.I,
)

_SECTION_WEIGHT = {
    "Abstract": 0.5,
    "Introduction": 0.8,
    "Related Work": -0.5,
    "Preliminaries": 0.3,
    "Method": 1.5,
    "Experiment": 1.8,
    "Discussion": 0.6,
    "Conclusion": 0.7,
    "Front Matter": 0.2,
    "Body": 0.0,
    "References": -5.0,
}


def rule_rerank(
    hits: Sequence[RetrievalResult],
    query: str,
    *,
    preferred_sections: Sequence[str] | None = None,
) -> list[RetrievalResult]:
    """Re-score hits with section / keyword / numeric bonuses.

    Keeps relative semantic score as the base; applies small additive adjustments.
    """
    if not hits:
        return []

    preferred = {s for s in (preferred_sections or []) if s}
    q_terms = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", query)]
    q_terms = list(dict.fromkeys(q_terms))[:12]

    rescored: list[RetrievalResult] = []
    for hit in hits:
        meta = hit.record.metadata
        section = (meta.section_id or "Body").strip()
        text = hit.record.content or ""
        sub = (meta.subsection or "").lower()
        raw = (meta.raw_heading or "").lower()

        bonus = float(_SECTION_WEIGHT.get(section, 0.0))
        if preferred and section in preferred:
            bonus += 1.0
        if meta.chunk_type == "reference" or section == "References":
            bonus -= 5.0
        if _NUMERIC_RE.search(text):
            bonus += 0.8
        # Keyword overlap in subsection / body helps Backbone-style queries
        blob = f"{sub} {raw} {text[:400]}".lower()
        if q_terms:
            hits_kw = sum(1 for t in q_terms if t in blob)
            bonus += min(1.2, 0.25 * hits_kw)

        rescored.append(
            RetrievalResult(record=hit.record, score=float(hit.score) + bonus)
        )

    rescored.sort(key=lambda r: r.score, reverse=True)
    return rescored
