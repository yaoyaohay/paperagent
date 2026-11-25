"""Shared retrieval hit type (kept in database layer to avoid circular imports)."""

from __future__ import annotations

from dataclasses import dataclass

from app.chunk.chunk_record import ChunkRecord


@dataclass(frozen=True)
class RetrievalResult:
    record: ChunkRecord
    score: float

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "id": self.record.id,
            "content": self.record.content,
            "metadata": self.record.metadata.to_dict(),
        }
