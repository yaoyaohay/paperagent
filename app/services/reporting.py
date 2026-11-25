"""Report rendering helpers — structured document is the source of truth."""

from __future__ import annotations

from typing import Any

from app.domain.models import ReportPayload
from app.domain.report_document import CompareReportDocument, build_report_document
from app.rag.compare import CompareReport


def render_report(
    compare_result: CompareReport,
    review: dict[str, Any] | None = None,
) -> ReportPayload:
    document = document_from_compare(compare_result)
    data = compare_result.to_dict()
    data["document"] = document.to_dict()
    review_data = dict(review or {})
    if review_data:
        data["review"] = review_data
        document_dict = document.to_dict()
        document_dict["review"] = review_data
    else:
        document_dict = document.to_dict()
    return ReportPayload(
        markdown=compare_result.to_markdown(),
        data=data,
        citations=list(data.get("citations") or []),
        document=document_dict,
        review=review_data,
    )


def document_from_compare(compare_result: CompareReport) -> CompareReportDocument:
    return build_report_document(
        papers=compare_result.papers,
        dimensions=compare_result.dimensions,
        thesis=compare_result.thesis,
        analysis=compare_result.analysis,
        table=compare_result.table,
        detail=compare_result.detail,
        cross_summary=compare_result.cross_summary,
        citations=compare_result.citations,
        matrix_in=compare_result.matrix,
        raw_answer=compare_result.raw_answer,
    )


def document_from_payload_data(data: dict[str, Any]) -> dict[str, Any]:
    """Rebuild or return embedded document from stored report_json.data."""
    if isinstance(data.get("document"), dict) and data["document"].get("schema_version"):
        return data["document"]
    doc = build_report_document(
        papers=list(data.get("papers") or []),
        dimensions=list(data.get("dimensions") or []),
        thesis=str(data.get("thesis") or ""),
        analysis=dict(data.get("analysis") or {}),
        table=dict(data.get("table") or {}),
        detail=dict(data.get("detail") or {}),
        cross_summary=dict(data.get("cross_summary") or {}),
        citations=list(data.get("citations") or []),
        matrix_in=list(data.get("matrix") or []),
        raw_answer=str(data.get("raw_answer") or ""),
    )
    return doc.to_dict()


def cite_snippet_map(citations: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(c["index"]): c for c in citations if "index" in c}
