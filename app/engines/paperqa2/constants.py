"""Pinned PaperQA2 contract constants for Stage-1 adapter."""

from __future__ import annotations

# Verified in Phase-0 PoC
PINNED_PAPER_QA_VERSION = "2026.8.12"

# Bump when pickle layout / meta schema changes (forces re-ingest)
DOCS_CACHE_SCHEMA_VERSION = 1

DEFAULT_EMBEDDING = "st-sentence-transformers/all-MiniLM-L6-v2"

# Trusted relative pickle filename under users/{id}/pqa/
DOCS_PICKLE_NAME = "docs.v1.pkl"
META_JSON_NAME = "docs.meta.json"
LOCK_NAME = "docs.lock"
