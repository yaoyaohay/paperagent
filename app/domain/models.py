"""Product-level domain models (independent of FastAPI / FAISS details)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Paper:
    id: str
    filename: str
    title: str
    status: str  # pending | parsing | ready | failed
    chunk_count: int = 0
    error: str = ""
    created_at: str = ""
    updated_at: str = ""
    # Lightweight library metadata (year / task / method / datasets / …)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ComparisonTask:
    id: str
    paper_ids: list[str]
    paper_names: list[str]
    dimensions: list[str]
    status: str  # pending | parsing | retrieving | analyzing | reviewing | completed | failed
    stage: str = ""
    error: str = ""
    report_md: str = ""
    report_json: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "paper_ids": self.paper_ids,
            "paper_names": self.paper_names,
            "dimensions": self.dimensions,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "report_md": self.report_md,
            "report_json": self.report_json,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def to_summary_dict(self) -> dict[str, Any]:
        """List payload without heavy report bodies."""
        overview = ""
        doc = self.report_json.get("document") if isinstance(self.report_json, dict) else None
        if isinstance(doc, dict):
            overview = str((doc.get("overview") or {}).get("thesis") or "")[:160]
        return {
            "id": self.id,
            "paper_ids": self.paper_ids,
            "paper_names": self.paper_names,
            "dimensions": self.dimensions,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "paper_count": len(self.paper_ids),
            "has_report": self.status == "completed" and bool(self.report_md or self.report_json),
            "thesis_preview": overview,
        }


@dataclass
class ReportPayload:
    """Rendered report ready for API / frontend."""

    markdown: str
    data: dict[str, Any]
    citations: list[dict[str, Any]] = field(default_factory=list)
    document: dict[str, Any] = field(default_factory=dict)
    review: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "markdown": self.markdown,
            "data": self.data,
            "citations": self.citations,
            "document": self.document,
            "review": self.review,
        }
