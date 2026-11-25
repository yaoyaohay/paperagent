"""Compare workflow as explicit stages (LangGraph-ready shape)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.comparison import ComparisonService


@dataclass
class CompareState:
    task_id: str
    status: str = "pending"
    stage: str = ""
    error: str = ""
    report: dict[str, Any] = field(default_factory=dict)


def run_compare_workflow(
    task_id: str,
    *,
    user_id: int,
    service: ComparisonService | None = None,
) -> CompareState:
    """Linear workflow wrapper around ComparisonService.run_task."""
    svc = service or ComparisonService(user_id)
    task = svc.run_task(task_id)
    return CompareState(
        task_id=task.id,
        status=task.status,
        stage=task.stage,
        error=task.error,
        report=task.report_json if task.status == "completed" else {},
    )
