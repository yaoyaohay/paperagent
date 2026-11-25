"""PostgreSQL repository for papers / comparisons (user-scoped)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ComparisonRow, PaperRow
from app.db.session import get_session_factory
from app.domain.models import ComparisonTask, Paper


def _ts(value: datetime | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _strip_null_chars(value: Any) -> Any:
    """Postgres JSONB/text reject U+0000; PDF evidence snippets can contain it."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: _strip_null_chars(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_null_chars(v) for v in value]
    return value


class PgRepository:
    """User-scoped R/W for papers and comparisons."""

    def __init__(self, user_id: int) -> None:
        self.user_id = int(user_id)
        self._factory = get_session_factory()

    def _session(self) -> Session:
        return self._factory()

    def create_paper(self, filename: str, title: str | None = None) -> Paper:
        paper_id = str(uuid4())
        row = PaperRow(
            id=paper_id,
            user_id=self.user_id,
            filename=filename,
            title=title or Path(filename).stem,
            status="pending",
            chunk_count=0,
            error="",
            meta_json={},
        )
        db = self._session()
        try:
            db.add(row)
            db.commit()
            db.refresh(row)
            return _paper_from_orm(row)
        finally:
            db.close()

    def update_paper(
        self,
        paper_id: str,
        *,
        status: str | None = None,
        chunk_count: int | None = None,
        error: str | None = None,
        title: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Paper | None:
        db = self._session()
        try:
            row = db.execute(
                select(PaperRow).where(
                    PaperRow.id == paper_id, PaperRow.user_id == self.user_id
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if status is not None:
                row.status = status
            if chunk_count is not None:
                row.chunk_count = chunk_count
            if error is not None:
                row.error = error
            if title is not None:
                row.title = title
            if meta is not None:
                row.meta_json = meta
            row.updated_at = _now()
            db.commit()
            db.refresh(row)
            return _paper_from_orm(row)
        finally:
            db.close()

    def get_paper(self, paper_id: str) -> Paper | None:
        db = self._session()
        try:
            row = db.execute(
                select(PaperRow).where(
                    PaperRow.id == paper_id, PaperRow.user_id == self.user_id
                )
            ).scalar_one_or_none()
            return _paper_from_orm(row) if row else None
        finally:
            db.close()

    def get_paper_by_filename(self, filename: str) -> Paper | None:
        db = self._session()
        try:
            row = db.execute(
                select(PaperRow)
                .where(
                    PaperRow.user_id == self.user_id,
                    PaperRow.filename == filename,
                )
                .order_by(PaperRow.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()
            return _paper_from_orm(row) if row else None
        finally:
            db.close()

    def list_papers(self) -> list[Paper]:
        db = self._session()
        try:
            rows = db.execute(
                select(PaperRow)
                .where(PaperRow.user_id == self.user_id)
                .order_by(PaperRow.created_at.desc())
            ).scalars().all()
            return [_paper_from_orm(r) for r in rows]
        finally:
            db.close()

    def create_comparison(
        self,
        paper_ids: list[str],
        paper_names: list[str],
        dimensions: list[str],
    ) -> ComparisonTask:
        task_id = str(uuid4())
        row = ComparisonRow(
            id=task_id,
            user_id=self.user_id,
            paper_ids=list(paper_ids),
            paper_names=list(paper_names),
            dimensions=list(dimensions),
            status="pending",
            stage="queued",
            error="",
            report_summary={},
        )
        db = self._session()
        try:
            db.add(row)
            db.commit()
            db.refresh(row)
            return _comparison_from_orm(row)
        finally:
            db.close()

    def update_comparison(
        self,
        task_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        error: str | None = None,
        report_md: str | None = None,
        report_json: dict[str, Any] | None = None,
    ) -> ComparisonTask | None:
        db = self._session()
        try:
            row = db.execute(
                select(ComparisonRow).where(
                    ComparisonRow.id == task_id,
                    ComparisonRow.user_id == self.user_id,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if status is not None:
                row.status = status
            if stage is not None:
                row.stage = stage
            if error is not None:
                row.error = _strip_null_chars(error)
            summary = dict(row.report_summary or {})
            if report_json is not None:
                summary.update(_strip_null_chars(report_json))
            if report_md is not None:
                summary["markdown"] = _strip_null_chars(report_md)
            if report_md is not None or report_json is not None:
                row.report_summary = _strip_null_chars(summary)
            row.updated_at = _now()
            db.commit()
            db.refresh(row)
            return _comparison_from_orm(row)
        finally:
            db.close()

    def get_comparison(self, task_id: str) -> ComparisonTask | None:
        db = self._session()
        try:
            row = db.execute(
                select(ComparisonRow).where(
                    ComparisonRow.id == task_id,
                    ComparisonRow.user_id == self.user_id,
                )
            ).scalar_one_or_none()
            return _comparison_from_orm(row) if row else None
        finally:
            db.close()

    def list_comparisons(self, limit: int = 50) -> list[ComparisonTask]:
        db = self._session()
        try:
            rows = db.execute(
                select(ComparisonRow)
                .where(ComparisonRow.user_id == self.user_id)
                .order_by(ComparisonRow.created_at.desc())
                .limit(limit)
            ).scalars().all()
            return [_comparison_from_orm(r) for r in rows]
        finally:
            db.close()

    def delete_comparison(self, task_id: str) -> bool:
        db = self._session()
        try:
            row = db.execute(
                select(ComparisonRow).where(
                    ComparisonRow.id == task_id,
                    ComparisonRow.user_id == self.user_id,
                )
            ).scalar_one_or_none()
            if row is None:
                return False
            db.delete(row)
            db.commit()
            return True
        finally:
            db.close()


def list_stuck_paper_jobs() -> list[tuple[int, str]]:
    """(user_id, paper_id) for pending/parsing papers — startup recovery."""
    factory = get_session_factory()
    db = factory()
    try:
        rows = db.execute(
            select(PaperRow.id, PaperRow.user_id).where(
                PaperRow.status.in_(("pending", "parsing"))
            )
        ).all()
        return [(int(uid), str(pid)) for pid, uid in rows]
    finally:
        db.close()


def _paper_from_orm(row: PaperRow) -> Paper:
    meta = row.meta_json if isinstance(row.meta_json, dict) else {}
    return Paper(
        id=row.id,
        filename=row.filename,
        title=row.title or "",
        status=row.status,
        chunk_count=int(row.chunk_count or 0),
        error=row.error or "",
        created_at=_ts(row.created_at),
        updated_at=_ts(row.updated_at),
        meta=meta,
    )


def _comparison_from_orm(row: ComparisonRow) -> ComparisonTask:
    summary = row.report_summary if isinstance(row.report_summary, dict) else {}
    report_md = str(summary.get("markdown") or "")
    # Full payload lives in report_summary (markdown + data + document + …)
    report_json = dict(summary)
    return ComparisonTask(
        id=row.id,
        paper_ids=list(row.paper_ids or []),
        paper_names=list(row.paper_names or []),
        dimensions=list(row.dimensions or []),
        status=row.status,
        stage=row.stage or "",
        error=row.error or "",
        report_md=report_md,
        report_json=report_json,
        created_at=_ts(row.created_at),
        updated_at=_ts(row.updated_at),
    )
