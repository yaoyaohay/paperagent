"""Rewrite PaperQA2 ``pqac-…`` citations into PaperAgent ``[n]`` for the frontend."""

from __future__ import annotations

import re
from typing import Any

from paperqa.utils import get_citation_ids

from app.engines.paperqa2.types import EvidenceItem

_PAREN_CITED = re.compile(r"\((?:\s*\[\d+\]\s*[,;]?\s*)+\)")
_BRACKET_NUM = re.compile(r"\[(\d+)\]")


def rewrite_answer_to_index_cites(
    raw_answer: str,
    evidence: list[EvidenceItem],
) -> tuple[str, dict[str, Any]]:
    """Map ``pqac-xxxxxxxx`` → ``[index]`` so ``withCites()`` can bind clicks.

    Returns ``(answer_text, audit)`` where audit reports coverage gaps.
    """
    id_to_idx = {e.context_id: int(e.index) for e in evidence if e.context_id}
    valid_idxs = {int(e.index) for e in evidence}
    text = raw_answer or ""
    hallucinated: list[str] = []
    used: list[int] = []

    for cid in get_citation_ids(text):
        if cid in id_to_idx:
            idx = id_to_idx[cid]
            text = text.replace(cid, f"[{idx}]")
            used.append(idx)
        else:
            hallucinated.append(cid)
            text = text.replace(cid, "")

    def _collapse(match: re.Match[str]) -> str:
        nums = _BRACKET_NUM.findall(match.group(0))
        return "".join(f"[{n}]" for n in nums)

    text = _PAREN_CITED.sub(_collapse, text)
    # Tidy leftover empty parens / double spaces from stripped hallucinations
    text = re.sub(r"\(\s*[,;]?\s*\)", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()

    cited_nums = [int(x) for x in _BRACKET_NUM.findall(text)]
    orphan = sorted(set(cited_nums) - valid_idxs)
    unused = sorted(valid_idxs - set(cited_nums))

    audit = {
        "cited_indexes": cited_nums,
        "unique_cited": sorted(set(cited_nums)),
        "orphan_indexes": orphan,
        "unused_evidence_indexes": unused,
        "hallucinated_pqac": hallucinated,
        "coverage_ok": len(orphan) == 0 and len(hallucinated) == 0,
        "n_evidence": len(evidence),
    }
    return text, audit
