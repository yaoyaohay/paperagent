"""ChunkRecord — retrieval-ready chunk with content + metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


# Stable Level-1 labels used for dimension-scoped retrieval
LEVEL1_SECTIONS = frozenset(
    {
        "Abstract",
        "Front Matter",
        "Introduction",
        "Related Work",
        "Preliminaries",
        "Method",
        "Experiment",
        "Discussion",
        "Conclusion",
        "References",
        "Body",
    }
)


def normalize_section(section: str | None) -> str:
    """Clamp section_id to LEVEL1_SECTIONS; unknown headings become Body."""
    s = (section or "").strip()
    if s in LEVEL1_SECTIONS:
        return s
    if not s:
        return "Body"
    # Reuse detector mapping for "Methods" / "III. METHOD" etc.
    try:
        from app.chunk.section_detector import canonicalize_title

        canon = canonicalize_title(s)
    except Exception:  # noqa: BLE001
        canon = None
    if canon and canon in LEVEL1_SECTIONS:
        return canon
    return "Body"


@dataclass(frozen=True)
class ChunkMetadata:
    """Provenance for a chunk. Field meanings are unique (no overloaded title)."""

    paper_id: str
    section_id: str
    source: str = ""
    raw_heading: str = ""  # original Level-1 heading text
    subsection: str = ""  # Level-2 nearest heading (may hold rejected dirty titles)
    page_start: int | None = None
    page_end: int | None = None
    chunk_type: str = "text"  # text | table | caption | equation | reference
    level: int = 1

    @property
    def title(self) -> str:
        """Compat alias → section_id (old call sites / prompts)."""
        return self.section_id

    @property
    def page(self) -> int | None:
        """Compat alias → page_start."""
        return self.page_start

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        # Persist compat keys for older readers
        data["title"] = self.section_id
        data["page"] = self.page_start
        return data


@dataclass(frozen=True)
class ChunkRecord:
    """Standard unit passed to Embedding / VectorStore / Retriever."""

    id: str
    content: str
    metadata: ChunkMetadata
    start: int = 0
    end: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "content": self.content,
            "metadata": self.metadata.to_dict(),
            "start": self.start,
            "end": self.end,
        }

    @property
    def is_reference(self) -> bool:
        return (
            self.metadata.chunk_type == "reference"
            or self.metadata.section_id == "References"
        )


def page_for_offset(offset: int, page_starts: list[int]) -> int | None:
    """Map a character offset in full_text to 1-based page number."""
    if not page_starts:
        return None
    page = 1
    for i, start in enumerate(page_starts):
        if offset >= start:
            page = i + 1
        else:
            break
    return page


def chunks_to_records(
    chunks: list[Any],
    *,
    paper_id: str,
    source: str = "",
    page_starts: list[int] | None = None,
    skip_references: bool = True,
) -> list[ChunkRecord]:
    """Convert TextChunk-like objects into ChunkRecord list."""
    pid = (paper_id or "").strip()
    if not pid:
        raise ValueError("paper_id is required for ChunkRecord")

    records: list[ChunkRecord] = []
    starts = page_starts or []
    for c in chunks:
        raw_section = getattr(c, "section", None) or "Body"
        subsection = str(getattr(c, "subsection", None) or "")
        raw_heading = str(getattr(c, "raw_heading", None) or "")
        chunk_type = str(getattr(c, "chunk_type", None) or "text")
        start = int(getattr(c, "start", 0) or 0)
        end = int(getattr(c, "end", 0) or 0)
        text = getattr(c, "text", "") or ""
        cid = getattr(c, "id", len(records))

        section_id = normalize_section(raw_section)
        # Dirty non-Level-1 labels fall into subsection instead of polluting section_id
        if section_id == "Body" and raw_section not in LEVEL1_SECTIONS and raw_section != "Body":
            if not subsection:
                subsection = str(raw_section)
            if not raw_heading:
                raw_heading = str(raw_section)

        if skip_references and (
            chunk_type == "reference" or section_id == "References" or raw_section == "References"
        ):
            continue

        if section_id == "References":
            chunk_type = "reference"

        p0 = page_for_offset(start, starts)
        p1 = page_for_offset(max(start, end - 1), starts) if end > start else p0

        records.append(
            ChunkRecord(
                id=f"{pid}:{cid}",
                content=text,
                metadata=ChunkMetadata(
                    paper_id=pid,
                    section_id=section_id,
                    source=source,
                    raw_heading=raw_heading or (
                        raw_section if section_id != "Body" else section_id
                    ),
                    subsection=subsection,
                    page_start=p0,
                    page_end=p1,
                    chunk_type=chunk_type,
                    level=1,
                ),
                start=start,
                end=end,
            )
        )
    return records
