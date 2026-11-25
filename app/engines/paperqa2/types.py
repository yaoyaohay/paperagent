"""Stable DTOs for the PaperQA2 adapter (no paperqa types leaked)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


LocationStatus = Literal["exact", "unresolved"]


@dataclass(frozen=True)
class EvidenceItem:
    """Unified evidence row for future Ask/Compare wiring.

    ``context_id`` is session-ephemeral (PaperQA ``pqac-…``).
    ``source_text_id`` is a stable fingerprint of the underlying chunk text
    (paper_id + text_name + content hash) — do **not** treat context_id as a
    durable chunk primary key.
    """

    index: int
    paper_id: str
    source: str
    section: str
    snippet: str
    raw_text: str
    context_summary: str
    score: float
    context_id: str
    source_text_id: str
    citation: str
    page_start: int | None
    page_end: int | None
    location_status: LocationStatus
    # Citation-compatible alias used by existing UI helpers
    page: int | None = None
    chunk_id: str = ""  # = context_id for display only; not a durable PK
    docname: str = ""
    text_name: str = ""
    engine: str = "paperqa2"
    engine_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_citation_dict(self) -> dict[str, Any]:
        """Subset matching ``app.rag.qa.Citation.to_dict`` field names."""
        return {
            "index": self.index,
            "source": self.source,
            "section": self.section,
            "page": self.page if self.page is not None else self.page_start,
            "score": self.score,
            "chunk_id": self.chunk_id or self.context_id,
            "snippet": self.snippet,
        }


@dataclass
class IngestResult:
    paper_id: str
    dockey: str | None
    docname: str | None
    content_hash: str | None
    file_md5: str
    n_texts: int
    cache_hit: bool
    embeddings_ready: bool
    aadd_return: str | None
    reindexed: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ScopeReport:
    ok: bool
    allowed: tuple[str, ...]
    docs_keys: tuple[str, ...]
    text_keys: tuple[str, ...]
    index_keys: tuple[str, ...]
    leaks_docs: tuple[str, ...]
    leaks_texts: tuple[str, ...]
    leaks_index: tuple[str, ...]
    n_docs: int
    n_texts: int
    n_index: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
