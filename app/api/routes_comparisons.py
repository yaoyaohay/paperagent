"""Comparison task API (authenticated, user-scoped)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.deps import get_current_user
from app.db.models import User
from app.services.comparison import ComparisonService
from app.services.model_keys import MissingApiConfigError
from app.workflows.compare_flow import run_compare_workflow

router = APIRouter(tags=["comparisons"])


class CreateComparisonBody(BaseModel):
    paper_ids: list[str] = Field(..., min_length=2, max_length=5)
    dimensions: list[str] | None = None


def _run_job(user_id: int, task_id: str) -> None:
    run_compare_workflow(task_id, user_id=user_id)


@router.get("/dimensions")
def list_dimensions(user: User = Depends(get_current_user)) -> list[dict[str, str]]:
    return ComparisonService(user.id).available_dimensions()


@router.post("/comparisons")
def create_comparison(
    body: CreateComparisonBody,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    service = ComparisonService(user.id)
    try:
        task = service.create_task(body.paper_ids, body.dimensions)
    except MissingApiConfigError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "message": str(exc),
                "code": "missing_api_config",
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    background_tasks.add_task(_run_job, user.id, task.id)
    return task.to_dict()


@router.get("/comparisons")
def list_comparisons(user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    return [
        t.to_summary_dict()
        for t in ComparisonService(user.id).repo.list_comparisons()
    ]


@router.get("/comparisons/{task_id}")
def get_comparison(
    task_id: str, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    task = ComparisonService(user.id).get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    return task.to_dict()


@router.get("/comparisons/{task_id}/report")
def get_report(
    task_id: str, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    service = ComparisonService(user.id)
    report = service.get_report(task_id)
    if report is None:
        task = service.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Comparison not found")
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Report not ready",
                "status": task.status,
                "stage": task.stage,
                "error": task.error,
            },
        )
    return report.to_dict()


@router.delete("/comparisons/{task_id}")
def delete_comparison(
    task_id: str, user: User = Depends(get_current_user)
) -> dict[str, Any]:
    ok = ComparisonService(user.id).delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Comparison not found")
    return {"ok": True, "id": task_id}
