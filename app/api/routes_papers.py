"""Paper library API (authenticated, user-scoped)."""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.deps import get_current_user
from app.db.models import User
from app.services.library import get_library

router = APIRouter(tags=["papers"])


class UploadPaperBody(BaseModel):
    filename: str = Field(..., min_length=1)
    content_base64: str = Field(..., min_length=1)


def _ingest_job(user_id: int, paper_id: str) -> None:
    get_library(user_id).ingest_paper(paper_id)


def _find_duplicate(library, filename: str):
    name = Path(filename).name
    key = name.lower()
    for paper in library.list_papers():
        if Path(paper.filename).name.lower() == key:
            return paper
    return library.repo.get_paper_by_filename(name)


@router.post("/papers/upload")
def upload_paper(
    body: UploadPaperBody,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
) -> dict:
    filename = Path(body.filename.strip()).name
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")
    try:
        content = base64.b64decode(body.content_base64, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid base64 content") from exc
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    library = get_library(user.id)
    existing = _find_duplicate(library, filename)
    if existing is not None:
        # Failed rows block re-upload by filename; allow retry ingest instead of dead-end 409.
        if str(existing.status) == "failed":
            library.repo.update_paper(existing.id, status="pending", error="")
            background_tasks.add_task(_ingest_job, user.id, existing.id)
            paper = library.get_paper(existing.id) or existing
            out = paper.to_dict() if hasattr(paper, "to_dict") else {"id": existing.id}
            out["retried"] = True
            out["message"] = "检测到同名失败论文，已重新排队解析（不重复存文件）。"
            return out
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    f"论文「{filename}」已在库中，无需重复上传，也不会再次 Embedding。"
                    f"当前状态：{existing.status}。"
                ),
                "code": "duplicate_filename",
                "paper_id": existing.id,
                "filename": existing.filename,
                "status": existing.status,
            },
        )

    paper = library.save_upload(filename, content)
    background_tasks.add_task(_ingest_job, user.id, paper.id)
    return paper.to_dict()


@router.get("/papers")
def list_papers(user: User = Depends(get_current_user)) -> list[dict]:
    return [p.to_dict() for p in get_library(user.id).list_papers()]


@router.get("/papers/{paper_id}")
def get_paper(
    paper_id: str, user: User = Depends(get_current_user)
) -> dict:
    paper = get_library(user.id).get_paper(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    return paper.to_dict()
