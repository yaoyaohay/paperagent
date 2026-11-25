"""Text Chunker — Day 2: fixed-length chunks with structured output.

Upgrade path (not all implemented today):
1. Fixed length (this file)
2. Overlap
3. Semantic
4. Section-aware
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class TextChunk:
    """One chunk of text. Structured so we can later add page / section / bbox."""

    id: int
    text: str
    start: int
    end: int
    section: str | None = None
    subsection: str = ""
    raw_heading: str = ""
    chunk_type: str = "text"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TextChunker:
    """Split long text into fixed-size chunks (V1).

    Usage:
        chunker = TextChunker(parser.full_text)
        chunks = chunker.chunk()
    """

    def __init__(
        self,
        text: str,
        chunk_size: int = 800,
        overlap: int = 0,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be > 0")
        if overlap < 0:
            raise ValueError("overlap must be >= 0")
        if overlap >= chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")

        self.text = text or ""
        self.chunk_size = chunk_size
        self.overlap = overlap  # V1 default 0; V2 will use overlap > 0
        self._chunks: list[TextChunk] | None = None

    def chunk(self) -> list[TextChunk]:
        """Return structured chunks. Prefers breaking near whitespace (not mid-word)."""
        if self._chunks is not None:
            return self._chunks

        text = self.text
        if not text.strip():
            self._chunks = []
            return self._chunks

        chunks: list[TextChunk] = []
        start = 0
        n = len(text)
        chunk_id = 0

        while start < n:
            hard_end = min(start + self.chunk_size, n)
            end = hard_end

            # Prefer a cleaner break: last whitespace inside the window
            if hard_end < n:
                window = text[start:hard_end]
                break_at = max(window.rfind("\n"), window.rfind(" "), window.rfind("\t"))
                # Only use soft break if we still keep a reasonable amount of text
                if break_at >= self.chunk_size // 4:
                    end = start + break_at + 1

            piece = text[start:end].strip()
            if piece:
                chunks.append(
                    TextChunk(
                        id=chunk_id,
                        text=piece,
                        start=start,
                        end=end,
                    )
                )
                chunk_id += 1

            if end >= n:
                break

            # Advance; overlap reserved for V2 (default 0 → no overlap)
            next_start = end - self.overlap
            if next_start <= start:
                next_start = end
            start = next_start

        self._chunks = chunks
        return self._chunks

    def get_statistics(self) -> dict[str, Any]:
        """Summary stats for debugging / tuning chunk_size."""
        chunks = self.chunk()
        lengths = [len(c.text) for c in chunks]
        if not lengths:
            return {
                "chunk_count": 0,
                "total_chars": len(self.text),
                "chunk_size": self.chunk_size,
                "overlap": self.overlap,
                "avg_chunk_chars": 0,
                "min_chunk_chars": 0,
                "max_chunk_chars": 0,
            }

        return {
            "chunk_count": len(chunks),
            "total_chars": len(self.text),
            "chunk_size": self.chunk_size,
            "overlap": self.overlap,
            "avg_chunk_chars": round(sum(lengths) / len(lengths), 2),
            "min_chunk_chars": min(lengths),
            "max_chunk_chars": max(lengths),
        }
