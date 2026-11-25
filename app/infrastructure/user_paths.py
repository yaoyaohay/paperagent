"""Per-user workspace paths on local disk (Storage stand-in)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.utils.config import get_backend_settings


@dataclass(frozen=True)
class UserPaths:
    user_id: int
    root: Path
    papers: Path
    index: Path
    reports: Path
    pqa: Path  # PaperQA2 Docs cache (Stage-1); does not replace FAISS index/

    @classmethod
    def for_user(cls, user_id: int) -> "UserPaths":
        root = get_backend_settings().pa_data_path / "users" / str(user_id)
        paths = cls(
            user_id=user_id,
            root=root,
            papers=root / "papers",
            index=root / "index",
            reports=root / "reports",
            pqa=root / "pqa",
        )
        for p in (paths.root, paths.papers, paths.index, paths.reports, paths.pqa):
            p.mkdir(parents=True, exist_ok=True)
        return paths
