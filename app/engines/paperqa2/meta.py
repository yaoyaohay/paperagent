"""Cache validity fingerprint for per-user Docs pickle."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.engines.paperqa2.constants import (
    DOCS_CACHE_SCHEMA_VERSION,
    META_JSON_NAME,
    PINNED_PAPER_QA_VERSION,
)


@dataclass
class DocsCacheMeta:
    schema_version: int
    engine: str
    engine_version: str
    embedding: str
    chunk_chars: int
    overlap: int
    paper_hashes: dict[str, str]  # paper_id -> file md5
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocsCacheMeta":
        return cls(
            schema_version=int(data.get("schema_version") or 0),
            engine=str(data.get("engine") or ""),
            engine_version=str(data.get("engine_version") or ""),
            embedding=str(data.get("embedding") or ""),
            chunk_chars=int(data.get("chunk_chars") or 0),
            overlap=int(data.get("overlap") or 0),
            paper_hashes={
                str(k): str(v) for k, v in (data.get("paper_hashes") or {}).items()
            },
            updated_at=str(data.get("updated_at") or ""),
        )


def meta_path(pqa_dir: Path) -> Path:
    return pqa_dir / META_JSON_NAME


def load_meta(pqa_dir: Path) -> DocsCacheMeta | None:
    path = meta_path(pqa_dir)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    return DocsCacheMeta.from_dict(data)


def save_meta(pqa_dir: Path, meta: DocsCacheMeta) -> Path:
    pqa_dir.mkdir(parents=True, exist_ok=True)
    path = meta_path(pqa_dir)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(meta.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def build_expected_meta(
    *,
    embedding: str,
    chunk_chars: int,
    overlap: int,
    paper_hashes: dict[str, str] | None = None,
) -> DocsCacheMeta:
    return DocsCacheMeta(
        schema_version=DOCS_CACHE_SCHEMA_VERSION,
        engine="paperqa2",
        engine_version=PINNED_PAPER_QA_VERSION,
        embedding=embedding,
        chunk_chars=chunk_chars,
        overlap=overlap,
        paper_hashes=dict(paper_hashes or {}),
    )


def meta_compatible(existing: DocsCacheMeta | None, expected: DocsCacheMeta) -> bool:
    if existing is None:
        return False
    return (
        existing.schema_version == expected.schema_version
        and existing.engine == expected.engine
        and existing.engine_version == expected.engine_version
        and existing.embedding == expected.embedding
        and existing.chunk_chars == expected.chunk_chars
        and existing.overlap == expected.overlap
    )
