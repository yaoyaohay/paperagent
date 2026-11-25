"""Trusted-path Docs persistence (pickle) with cache meta + file locks."""

from __future__ import annotations

import pickle
from pathlib import Path

from paperqa import Docs

from app.engines.paperqa2.constants import DOCS_PICKLE_NAME, PINNED_PAPER_QA_VERSION
from app.engines.paperqa2.locks import acquire_file_lock, user_docs_lock_path
from app.engines.paperqa2.meta import (
    DocsCacheMeta,
    build_expected_meta,
    load_meta,
    meta_compatible,
    save_meta,
)


class UntrustedDocsPathError(ValueError):
    """Raised when pickle path escapes the user pqa directory."""


def docs_pickle_path(pqa_dir: Path) -> Path:
    return pqa_dir / DOCS_PICKLE_NAME


def _assert_trusted_path(path: Path, pqa_dir: Path) -> Path:
    resolved = path.resolve()
    root = pqa_dir.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise UntrustedDocsPathError(
            f"Refusing to load Docs pickle outside trusted pqa dir: {resolved}"
        ) from exc
    if resolved.name != DOCS_PICKLE_NAME and not resolved.name.endswith(".pkl"):
        raise UntrustedDocsPathError(f"Unexpected Docs pickle name: {resolved.name}")
    return resolved


def save_docs(docs: Docs, pqa_dir: Path, *, meta: DocsCacheMeta | None = None) -> Path:
    pqa_dir.mkdir(parents=True, exist_ok=True)
    path = _assert_trusted_path(docs_pickle_path(pqa_dir), pqa_dir)
    lock_path = user_docs_lock_path(pqa_dir)
    with acquire_file_lock(lock_path):
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("wb") as f:
            pickle.dump(docs, f, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(path)
        if meta is not None:
            save_meta(pqa_dir, meta)
    return path


def load_docs(pqa_dir: Path) -> Docs:
    path = _assert_trusted_path(docs_pickle_path(pqa_dir), pqa_dir)
    if not path.exists():
        raise FileNotFoundError(path)
    lock_path = user_docs_lock_path(pqa_dir)
    with acquire_file_lock(lock_path):
        with path.open("rb") as f:
            obj = pickle.load(f)  # noqa: S301 — trusted path only
    if not isinstance(obj, Docs):
        raise TypeError(f"Expected Docs, got {type(obj)}")
    return obj


def load_docs_if_compatible(
    pqa_dir: Path,
    *,
    embedding: str,
    chunk_chars: int,
    overlap: int,
) -> Docs | None:
    """Return Docs only when pickle exists and cache meta matches config."""
    path = docs_pickle_path(pqa_dir)
    if not path.exists():
        return None
    expected = build_expected_meta(
        embedding=embedding, chunk_chars=chunk_chars, overlap=overlap
    )
    existing = load_meta(pqa_dir)
    if not meta_compatible(existing, expected):
        return None
    try:
        return load_docs(pqa_dir)
    except Exception:  # noqa: BLE001
        return None


def new_docs(*, user_id: int) -> Docs:
    return Docs(name=f"user-{user_id}-paperqa2-{PINNED_PAPER_QA_VERSION}")
