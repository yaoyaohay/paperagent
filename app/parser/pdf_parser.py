"""PDF Parser — Day 1: open PDF, page count, full text.

Later modules (Chunk / Embedding / RAG) consume this class's output.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import fitz  # PyMuPDF


class PDFParser:
    """Object-oriented PDF parser. Interfaces reserved for incremental growth."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"PDF not found: {self.path}")
        if self.path.suffix.lower() != ".pdf":
            raise ValueError(f"Expected a .pdf file, got: {self.path}")

        self.document: fitz.Document | None = None
        self._full_text: str | None = None
        self._metadata: dict[str, Any] | None = None
        self._page_starts: list[int] | None = None

        self.load_pdf()

    def load_pdf(self) -> fitz.Document:
        """Open the PDF and keep the document handle on `self.document`."""
        self.document = fitz.open(self.path)
        self._full_text = None
        self._metadata = None
        self._page_starts = None
        return self.document

    def extract_text(self) -> str:
        """Extract plain text from every page (PyMuPDF page order)."""
        if self.document is None:
            raise RuntimeError("PDF is not loaded. Call load_pdf() first.")

        parts: list[str] = []
        page_starts: list[int] = []
        cursor = 0
        for index, page in enumerate(self.document):
            page_text = page.get_text("text")
            if index > 0:
                cursor += 1  # account for the joining '\n'
            page_starts.append(cursor)
            parts.append(page_text)
            cursor += len(page_text)

        text = "\n".join(parts).strip()
        # Recompute starts against stripped full_text: leading strip may shift offset 0
        # Keep page_starts relative to unstripped join, then clamp when mapping.
        self._page_starts = page_starts
        self._full_text = text
        return text

    @property
    def page_starts(self) -> list[int]:
        """Char offsets where each page begins inside the joined text (before final strip)."""
        if self._page_starts is None:
            self.extract_text()
        return list(self._page_starts or [])

    def get_metadata(self) -> dict[str, Any]:
        """Return PDF metadata dict. Day 1: pass-through from PyMuPDF (may be sparse)."""
        if self.document is None:
            raise RuntimeError("PDF is not loaded. Call load_pdf() first.")

        raw = self.document.metadata or {}
        # Normalize None → empty string for stable downstream use
        self._metadata = {k: (v if v is not None else "") for k, v in raw.items()}
        return self._metadata

    @property
    def page_count(self) -> int:
        if self.document is None:
            raise RuntimeError("PDF is not loaded. Call load_pdf() first.")
        return self.document.page_count

    @property
    def full_text(self) -> str:
        if self._full_text is None:
            return self.extract_text()
        return self._full_text

    @property
    def metadata(self) -> dict[str, Any]:
        if self._metadata is None:
            return self.get_metadata()
        return self._metadata

    @property
    def title(self) -> str:
        """Prefer PDF metadata title; fall back to file stem."""
        meta_title = (self.metadata.get("title") or "").strip()
        if meta_title:
            return meta_title
        return self.path.stem

    @property
    def references(self) -> list[str]:
        """Reserved. Day 1: not implemented."""
        return []

    def extract_sections(self) -> list[dict]:
        """Detect paper sections from full_text (delegates to SectionDetector)."""
        from app.chunk.section_detector import SectionDetector

        return SectionDetector(self.full_text).extract_sections()

    def close(self) -> None:
        """Release the underlying document handle."""
        if self.document is not None:
            self.document.close()
            self.document = None

    def __enter__(self) -> PDFParser:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
