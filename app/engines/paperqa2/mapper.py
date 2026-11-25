"""Map PaperQA2 Context/Text → stable EvidenceItem DTOs."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Sequence

from paperqa.types import Context, PQASession

from app.engines.paperqa2.constants import PINNED_PAPER_QA_VERSION
from app.engines.paperqa2.types import EvidenceItem, LocationStatus

_PAGE_RE = re.compile(
    r"pages?\s+(?P<lo>\d+)(?:\s*[-–]\s*(?P<hi>\d+))?",
    re.IGNORECASE,
)


def parse_page_range(text_name: str) -> tuple[int | None, int | None]:
    m = _PAGE_RE.search(text_name or "")
    if not m:
        return None, None
    lo = int(m.group("lo"))
    hi = int(m.group("hi")) if m.group("hi") else lo
    return lo, hi


def stable_source_text_id(paper_id: str, text_name: str, raw_text: str) -> str:
    """Durable chunk fingerprint — NOT the ephemeral Context.id."""
    digest = hashlib.sha1(
        f"{paper_id}\0{text_name}\0{raw_text}".encode("utf-8", errors="replace")
    ).hexdigest()[:16]
    return f"pqa-txt-{paper_id[:8]}-{digest}"


def context_to_evidence(ctx: Context, *, index: int) -> EvidenceItem:
    text = ctx.text
    doc = text.doc
    text_name = getattr(text, "name", "") or ""
    page_start, page_end = parse_page_range(text_name)
    raw = (text.text or "").strip()
    snippet = raw.replace("\n", " ")
    if len(snippet) > 220:
        snippet = snippet[:220] + "..."
    paper_id = str(getattr(doc, "dockey", "") or "")
    location: LocationStatus = "exact" if page_start is not None else "unresolved"
    context_id = str(ctx.id or "")
    return EvidenceItem(
        index=index,
        paper_id=paper_id,
        source=getattr(doc, "docname", "") or "",
        section=text_name,
        snippet=snippet,
        raw_text=raw,
        context_summary=(ctx.context or "").strip(),
        score=float(ctx.score),
        context_id=context_id,
        source_text_id=stable_source_text_id(paper_id, text_name, raw),
        citation=getattr(doc, "citation", "") or "",
        page_start=page_start,
        page_end=page_end,
        location_status=location,
        page=page_start,
        chunk_id=context_id,  # display alias only
        docname=getattr(doc, "docname", "") or "",
        text_name=text_name,
        engine="paperqa2",
        engine_version=PINNED_PAPER_QA_VERSION,
    )


def contexts_to_evidence(session: PQASession) -> list[EvidenceItem]:
    return [
        context_to_evidence(ctx, index=i)
        for i, ctx in enumerate(session.contexts, start=1)
    ]


def evidence_to_citation_dicts(items: Sequence[EvidenceItem]) -> list[dict[str, Any]]:
    return [item.to_citation_dict() for item in items]
