"""Vector store protocol — swap FAISS / Chroma later without touching Retriever."""

from __future__ import annotations

from typing import Protocol, Sequence

import numpy as np

from app.chunk.chunk_record import ChunkRecord
from app.database.results import RetrievalResult


class VectorStore(Protocol):
    def add(self, records: Sequence[ChunkRecord], vectors: np.ndarray) -> None: ...

    def search(
        self,
        query_vector: np.ndarray,
        top_k: int = 5,
        *,
        paper_ids: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        sections: Sequence[str] | None = None,
    ) -> list[RetrievalResult]: ...

    def __len__(self) -> int: ...
