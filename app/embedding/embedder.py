"""Embedding module — Day 4: text → dense vector (default BGE-M3)."""

from __future__ import annotations

import os
import threading
from typing import Sequence

import numpy as np

from app.chunk.chunk_record import ChunkRecord
from app.utils.config import get_settings
from app.utils.proxy import resolve_http_proxy

DEFAULT_MODEL = os.getenv("PAPERAGENT_EMBEDDING_MODEL", "BAAI/bge-m3")
_LOAD_LOCK = threading.Lock()


def _configure_hf_env() -> None:
    """Make HuggingFace hub usable in China / behind Clash."""
    settings = get_settings()
    # Prefer mirror unless user overrides
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

    proxy = resolve_http_proxy(settings.http_proxy or None)
    if proxy:
        # huggingface_hub uses these for downloads / HEAD checks
        os.environ.setdefault("HTTP_PROXY", proxy)
        os.environ.setdefault("HTTPS_PROXY", proxy)
        os.environ.setdefault("http_proxy", proxy)
        os.environ.setdefault("https_proxy", proxy)


class Embedder:
    """Lazy-loaded sentence-transformers embedder.

    Default model: BAAI/bge-m3 (good for English scientific text).
    Override with env PAPERAGENT_EMBEDDING_MODEL if needed.
    """

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or get_settings().embedding_model or DEFAULT_MODEL
        self._model = None
        self._dimension: int | None = None

    def _load(self) -> None:
        if self._model is not None:
            return
        # Concurrent loads of native Torch weights can crash on Windows.
        with _LOAD_LOCK:
            if self._model is not None:
                return
            _configure_hf_env()
            from sentence_transformers import SentenceTransformer

            # Prefer local cache to avoid huggingface.co HEAD timeouts.
            try:
                self._model = SentenceTransformer(
                    self.model_name, local_files_only=True
                )
            except Exception:
                self._model = SentenceTransformer(self.model_name)

            probe = self._model.encode(
                ["dimension probe"], normalize_embeddings=True
            )
            self._dimension = int(np.asarray(probe).shape[-1])

    @property
    def dimension(self) -> int:
        self._load()
        assert self._dimension is not None
        return self._dimension

    def embed(self, text: str) -> np.ndarray:
        """Embed a single string → 1D float32 vector (L2-normalized)."""
        vectors = self.embed_batch([text])
        return vectors[0]

    def embed_batch(self, texts: Sequence[str]) -> np.ndarray:
        """Embed many strings → (n, dim) float32 matrix (L2-normalized)."""
        self._load()
        assert self._model is not None
        cleaned = [t if t and t.strip() else " " for t in texts]
        vectors = self._model.encode(
            cleaned,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)

    def embed_records(self, records: Sequence[ChunkRecord]) -> np.ndarray:
        """Embed ChunkRecord.content fields in order."""
        return self.embed_batch([r.content for r in records])
