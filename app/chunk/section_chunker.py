"""Section-aware chunker: Level-1 sections → Level-2 spans → size chunks.

Priority for Scientific Paper RAG:
  1) respect subsection boundaries
  2) then apply chunk_size / overlap inside each span
  3) normalize section_id at the chunker gate
  4) keep Body (retrieval can down-weight it); skip References from the index
"""

from __future__ import annotations

from typing import Any

from .chunk_record import LEVEL1_SECTIONS, ChunkRecord, chunks_to_records, normalize_section
from .section_detector import Section, SectionDetector, Subheading
from .text_chunker import TextChunk, TextChunker


def _subsection_for_offset(
    offset: int, subheadings: tuple[Subheading, ...] | list[Subheading]
) -> str:
    current = ""
    for h in sorted(subheadings, key=lambda x: x.start):
        if h.start <= offset:
            current = h.title
        else:
            break
    return current


def _heading_body_start(full_text: str, heading_start: int) -> int:
    """Content after the heading line (skip the heading itself)."""
    nl = full_text.find("\n", heading_start)
    if nl < 0:
        return heading_start
    return nl + 1


class SectionChunker:
    """Paper-oriented chunker with subsection-first splitting."""

    def __init__(
        self,
        text: str,
        chunk_size: int = 800,
        overlap: int = 120,
        min_section_score: int = 70,
        source: str = "",
        page_starts: list[int] | None = None,
        paper_id: str = "",
        skip_references: bool = True,
    ) -> None:
        self.text = text or ""
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.source = source
        self.page_starts = page_starts or []
        self.paper_id = paper_id
        self.skip_references = skip_references
        self.detector = SectionDetector(self.text, min_score=min_section_score)
        self._chunks: list[TextChunk] | None = None
        self._sections: list[Section] | None = None

    def extract_sections(self) -> list[Section]:
        if self._sections is None:
            self._sections = self.detector.detect()
        return self._sections

    def _normalized_section_id(self, section: Section) -> str:
        """Gate: only LEVEL1 labels become section_id."""
        raw = (section.canonical or section.title or "Body").strip()
        return normalize_section(raw)

    def _spans_for_section(
        self, section: Section
    ) -> list[tuple[str, int, int, str]]:
        """Split a Level-1 section into (subsection, abs_start, abs_end, text) spans."""
        subs = sorted(section.subheadings, key=lambda h: h.start)
        body_start = section.start
        body_end = section.end
        full = self.text

        if not subs:
            text = full[body_start:body_end].strip()
            return [("", body_start, body_end, text)] if text else []

        spans: list[tuple[str, int, int, str]] = []
        first = subs[0]
        if first.start > body_start:
            pre = full[body_start:first.start].strip()
            if pre:
                spans.append(("", body_start, first.start, pre))

        for i, h in enumerate(subs):
            content_start = _heading_body_start(full, h.start)
            content_end = subs[i + 1].start if i + 1 < len(subs) else body_end
            if content_start >= content_end:
                continue
            text = full[content_start:content_end].strip()
            if text:
                spans.append((h.title, content_start, content_end, text))
        return spans

    def _emit_span_chunks(
        self,
        *,
        span_text: str,
        abs_start: int,
        abs_end: int,
        section_id: str,
        subsection: str,
        raw_heading: str,
        chunk_type: str,
        chunk_id: int,
    ) -> tuple[list[TextChunk], int]:
        out: list[TextChunk] = []
        if not span_text.strip():
            return out, chunk_id

        if len(span_text) <= self.chunk_size:
            out.append(
                TextChunk(
                    id=chunk_id,
                    text=span_text.strip(),
                    start=abs_start,
                    end=abs_end,
                    section=section_id,
                    subsection=subsection,
                    raw_heading=raw_heading,
                    chunk_type=chunk_type,
                )
            )
            return out, chunk_id + 1

        inner = TextChunker(span_text, self.chunk_size, self.overlap).chunk()
        for c in inner:
            out.append(
                TextChunk(
                    id=chunk_id,
                    text=c.text,
                    start=abs_start + c.start,
                    end=abs_start + c.end,
                    section=section_id,
                    subsection=subsection,
                    raw_heading=raw_heading,
                    chunk_type=chunk_type,
                )
            )
            chunk_id += 1
        return out, chunk_id

    def chunk(self) -> list[TextChunk]:
        if self._chunks is not None:
            return self._chunks

        sections = self.extract_sections()
        chunks: list[TextChunk] = []
        chunk_id = 0

        # Keep Body — better than dropping preamble / failed detection text.
        for section in sections:
            if not (section.text or "").strip() and not section.subheadings:
                continue

            section_id = self._normalized_section_id(section)
            chunk_type = "reference" if section_id == "References" else "text"
            raw_heading = section.title or section.canonical or section_id

            # Dirty detector labels that normalize to Body: keep text, stash original as subsection hint
            dirty_hint = ""
            if (
                section.canonical
                and section.canonical not in LEVEL1_SECTIONS
                and section_id == "Body"
            ):
                dirty_hint = section.canonical

            for sub_title, abs_start, abs_end, span_text in self._spans_for_section(
                section
            ):
                subsection = sub_title or dirty_hint
                emitted, chunk_id = self._emit_span_chunks(
                    span_text=span_text,
                    abs_start=abs_start,
                    abs_end=abs_end,
                    section_id=section_id,
                    subsection=subsection,
                    raw_heading=raw_heading,
                    chunk_type=chunk_type,
                    chunk_id=chunk_id,
                )
                chunks.extend(emitted)

        # Absolute fallback: detector returned nothing usable
        if not chunks and self.text.strip():
            base = TextChunker(self.text, self.chunk_size, self.overlap).chunk()
            chunks = [
                TextChunk(
                    id=i,
                    text=c.text,
                    start=c.start,
                    end=c.end,
                    section="Body",
                    subsection="",
                    raw_heading="Body",
                    chunk_type="text",
                )
                for i, c in enumerate(base)
            ]

        self._chunks = chunks
        return self._chunks

    def to_records(self) -> list[ChunkRecord]:
        """Build retrieval-ready ChunkRecords (References skipped by default)."""
        if not (self.paper_id or "").strip():
            raise ValueError("SectionChunker.paper_id is required before to_records()")
        return chunks_to_records(
            self.chunk(),
            paper_id=self.paper_id,
            source=self.source,
            page_starts=self.page_starts,
            skip_references=self.skip_references,
        )

    def get_statistics(self) -> dict[str, Any]:
        sections = self.extract_sections()
        chunks = self.chunk()
        indexed_count = sum(
            1
            for c in chunks
            if (c.chunk_type != "reference" and (c.section or "") != "References")
        )
        by_section: dict[str, int] = {}
        with_sub = 0
        for c in chunks:
            key = c.section or "Unknown"
            by_section[key] = by_section.get(key, 0) + 1
            if (c.subsection or "").strip():
                with_sub += 1

        empty_sub_ratio = (
            round(1.0 - (with_sub / len(chunks)), 3) if chunks else 0.0
        )
        ref_ratio = round(
            by_section.get("References", 0) / max(len(chunks), 1), 3
        )

        return {
            "section_count": len(sections),
            "sections": [normalize_section(s.canonical) for s in sections],
            "raw_headings": [s.title for s in sections],
            "chunk_count": len(chunks),
            "indexed_chunk_count": indexed_count,
            "chunks_by_section": by_section,
            "method_chunks": by_section.get("Method", 0),
            "experiment_chunks": by_section.get("Experiment", 0),
            "empty_subsection_ratio": empty_sub_ratio,
            "reference_ratio": ref_ratio,
            "chunk_size": self.chunk_size,
            "overlap": self.overlap,
            "source": self.source,
            "skip_references": self.skip_references,
        }
