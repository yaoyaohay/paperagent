"""Evidence gathering via Docs.aget_evidence → EvidenceItem list."""

from __future__ import annotations

from typing import Sequence

from paperqa import Docs, Settings

from app.engines.paperqa2.mapper import contexts_to_evidence
from app.engines.paperqa2.scope import assert_docs_scoped, project_docs, rebuild_scoped_index
from app.engines.paperqa2.types import EvidenceItem


class ScopeViolationError(RuntimeError):
    """Retrieved evidence escaped the allowed paper_id set."""


async def gather_evidence(
    docs: Docs,
    question: str,
    *,
    settings: Settings,
    paper_ids: Sequence[str] | None = None,
) -> list[EvidenceItem]:
    """Retrieve evidence, optionally scoped to ``paper_ids``.

    When ``paper_ids`` is set, projects a **new** Docs (docs+texts+index) before
    calling ``aget_evidence``. Post-checks that every hit's dockey is allowed.
    """
    work = docs
    allowed: set[str] | None = None
    if paper_ids is not None:
        allowed = {str(x) for x in paper_ids}
        if not allowed:
            return []
        work = project_docs(docs, allowed)
        await rebuild_scoped_index(work)
        report = assert_docs_scoped(work, allowed)
        if not report.ok:
            raise ScopeViolationError(
                f"Scoped Docs leaked keys: docs={report.leaks_docs} "
                f"texts={report.leaks_texts} index={report.leaks_index}"
            )

    session = await work.aget_evidence(question, settings=settings)
    items = contexts_to_evidence(session)
    if allowed is not None:
        leaked = [i for i in items if i.paper_id not in allowed]
        if leaked:
            raise ScopeViolationError(
                f"Evidence leaked foreign paper_ids: "
                f"{sorted({i.paper_id for i in leaked})}"
            )
    return items
