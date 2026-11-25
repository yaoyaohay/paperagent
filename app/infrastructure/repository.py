"""SQLite repository for papers and comparison tasks."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from app.domain.models import ComparisonTask, Paper
from app.infrastructure.paths import DB_PATH, ensure_data_dirs


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Repository:
    def __init__(self, db_path: Path | None = None) -> None:
        ensure_data_dirs()
        self.db_path = Path(db_path or DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS papers (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS comparisons (
                    id TEXT PRIMARY KEY,
                    paper_ids TEXT NOT NULL,
                    paper_names TEXT NOT NULL,
                    dimensions TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    report_md TEXT NOT NULL DEFAULT '',
                    report_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cols = {
                r[1]
                for r in conn.execute("PRAGMA table_info(papers)").fetchall()
            }
            if "meta_json" not in cols:
                conn.execute(
                    "ALTER TABLE papers ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'"
                )

    def create_paper(self, filename: str, title: str | None = None) -> Paper:
        paper = Paper(
            id=str(uuid4()),
            filename=filename,
            title=title or Path(filename).stem,
            status="pending",
            created_at=_now(),
            updated_at=_now(),
        )
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO papers
                (id, filename, title, status, chunk_count, error, created_at, updated_at, meta_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper.id,
                    paper.filename,
                    paper.title,
                    paper.status,
                    paper.chunk_count,
                    paper.error,
                    paper.created_at,
                    paper.updated_at,
                    json.dumps(paper.meta or {}, ensure_ascii=False),
                ),
            )
        return paper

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
        paper = self.get_paper(paper_id)
        if paper is None:
            return None
        if status is not None:
            paper.status = status
        if chunk_count is not None:
            paper.chunk_count = chunk_count
        if error is not None:
            paper.error = error
        if title is not None:
            paper.title = title
        if meta is not None:
            paper.meta = meta
        paper.updated_at = _now()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE papers
                SET title=?, status=?, chunk_count=?, error=?, updated_at=?, meta_json=?
                WHERE id=?
                """,
                (
                    paper.title,
                    paper.status,
                    paper.chunk_count,
                    paper.error,
                    paper.updated_at,
                    json.dumps(paper.meta or {}, ensure_ascii=False),
                    paper.id,
                ),
            )
        return paper

    def get_paper(self, paper_id: str) -> Paper | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM papers WHERE id=?", (paper_id,)
            ).fetchone()
        return _paper_from_row(row) if row else None

    def get_paper_by_filename(self, filename: str) -> Paper | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM papers WHERE filename=? ORDER BY created_at DESC LIMIT 1",
                (filename,),
            ).fetchone()
        return _paper_from_row(row) if row else None

    def list_papers(self) -> list[Paper]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM papers ORDER BY created_at DESC"
            ).fetchall()
        return [_paper_from_row(r) for r in rows]

    def create_comparison(
        self,
        paper_ids: list[str],
        paper_names: list[str],
        dimensions: list[str],
    ) -> ComparisonTask:
        task = ComparisonTask(
            id=str(uuid4()),
            paper_ids=list(paper_ids),
            paper_names=list(paper_names),
            dimensions=list(dimensions),
            status="pending",
            stage="queued",
            created_at=_now(),
            updated_at=_now(),
        )
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO comparisons
                (id, paper_ids, paper_names, dimensions, status, stage, error,
                 report_md, report_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.id,
                    json.dumps(task.paper_ids),
                    json.dumps(task.paper_names, ensure_ascii=False),
                    json.dumps(task.dimensions, ensure_ascii=False),
                    task.status,
                    task.stage,
                    task.error,
                    task.report_md,
                    json.dumps(task.report_json, ensure_ascii=False),
                    task.created_at,
                    task.updated_at,
                ),
            )
        return task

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
        task = self.get_comparison(task_id)
        if task is None:
            return None
        if status is not None:
            task.status = status
        if stage is not None:
            task.stage = stage
        if error is not None:
            task.error = error
        if report_md is not None:
            task.report_md = report_md
        if report_json is not None:
            task.report_json = report_json
        task.updated_at = _now()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE comparisons
                SET status=?, stage=?, error=?, report_md=?, report_json=?, updated_at=?
                WHERE id=?
                """,
                (
                    task.status,
                    task.stage,
                    task.error,
                    task.report_md,
                    json.dumps(task.report_json, ensure_ascii=False),
                    task.updated_at,
                    task.id,
                ),
            )
        return task

    def get_comparison(self, task_id: str) -> ComparisonTask | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM comparisons WHERE id=?", (task_id,)
            ).fetchone()
        return _comparison_from_row(row) if row else None

    def list_comparisons(self, limit: int = 50) -> list[ComparisonTask]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM comparisons ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_comparison_from_row(r) for r in rows]

    def delete_comparison(self, task_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM comparisons WHERE id=?", (task_id,))
            return cur.rowcount > 0


def _paper_from_row(row: sqlite3.Row) -> Paper:
    keys = set(row.keys())
    meta_raw = row["meta_json"] if "meta_json" in keys else "{}"
    try:
        meta = json.loads(meta_raw or "{}")
    except json.JSONDecodeError:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return Paper(
        id=row["id"],
        filename=row["filename"],
        title=row["title"],
        status=row["status"],
        chunk_count=int(row["chunk_count"]),
        error=row["error"] or "",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        meta=meta,
    )


def _comparison_from_row(row: sqlite3.Row) -> ComparisonTask:
    return ComparisonTask(
        id=row["id"],
        paper_ids=json.loads(row["paper_ids"]),
        paper_names=json.loads(row["paper_names"]),
        dimensions=json.loads(row["dimensions"]),
        status=row["status"],
        stage=row["stage"] or "",
        error=row["error"] or "",
        report_md=row["report_md"] or "",
        report_json=json.loads(row["report_json"] or "{}"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
