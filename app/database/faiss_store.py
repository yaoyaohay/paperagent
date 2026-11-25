"""FAISS-backed vector store with metadata filtering (paper_id / source / section)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

import faiss
import numpy as np

from app.chunk.chunk_record import ChunkMetadata, ChunkRecord
from app.database.results import RetrievalResult

# Bump when chunk metadata / indexing rules change (forces per-user rebuild).
INDEX_SCHEMA_VERSION = 4


class FaissVectorStore:
    """In-memory FAISS IndexFlatIP (cosine via L2-normalized vectors).

    Filtering strategy for MVP:
    - No filter → FAISS top-k
    - With paper_id / source / section filter → score matching rows (exact, small corpora)
    Identity for delete / owned-by-paper checks is always paper_id.
    """

    def __init__(self, dimension: int) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be > 0")
        self.dimension = dimension
        self._index = faiss.IndexFlatIP(dimension)
        self._records: list[ChunkRecord] = []
        self._vectors: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self._records)

    def add(self, records: Sequence[ChunkRecord], vectors: np.ndarray) -> None:
        if len(records) == 0:
            return
        matrix = np.asarray(vectors, dtype=np.float32)
        if matrix.ndim != 2:
            raise ValueError("vectors must be 2-D (n, dim)")
        if matrix.shape[0] != len(records):
            raise ValueError("records and vectors length mismatch")
        if matrix.shape[1] != self.dimension:
            raise ValueError(f"expected dim={self.dimension}, got {matrix.shape[1]}")

        # Ensure L2-normalized for IP ≈ cosine
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-12)
        matrix = matrix / norms

        self._index.add(matrix)
        self._records.extend(records)
        if self._vectors is None:
            self._vectors = matrix
        else:
            self._vectors = np.vstack([self._vectors, matrix])

    def _rebuild_keeping(self, keep_idx: list[int]) -> int:
        """Rebuild index from keep indices; return number of removed rows."""
        removed = len(self._records) - len(keep_idx)
        if removed == 0:
            return 0
        if not keep_idx:
            self._index = faiss.IndexFlatIP(self.dimension)
            self._records = []
            self._vectors = None
            return removed
        assert self._vectors is not None
        kept_records = [self._records[i] for i in keep_idx]
        kept_vectors = self._vectors[np.asarray(keep_idx, dtype=np.int64)]
        self._index = faiss.IndexFlatIP(self.dimension)
        self._index.add(kept_vectors)
        self._records = kept_records
        self._vectors = kept_vectors
        return removed

    def remove_paper_ids(self, paper_ids: Sequence[str]) -> int:
        """Drop all chunks belonging to the given paper_id(s)."""
        drop = {p for p in paper_ids if p}
        if not drop or not self._records:
            return 0
        keep_idx = [
            i
            for i, r in enumerate(self._records)
            if r.metadata.paper_id not in drop
        ]
        return self._rebuild_keeping(keep_idx)

    def remove_sources(self, sources: Sequence[str]) -> int:
        """Legacy: drop by source filename. Prefer remove_paper_ids."""
        drop = {s for s in sources if s}
        if not drop or not self._records:
            return 0
        keep_idx = [
            i
            for i, r in enumerate(self._records)
            if r.metadata.source not in drop
        ]
        return self._rebuild_keeping(keep_idx)

    def has_paper_id(self, paper_id: str) -> bool:
        pid = (paper_id or "").strip()
        if not pid:
            return False
        return any(r.metadata.paper_id == pid for r in self._records)

    def search(
        self,
        query_vector: np.ndarray,
        top_k: int = 5,
        *,
        paper_ids: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        sections: Sequence[str] | None = None,
    ) -> list[RetrievalResult]:
        if len(self._records) == 0:
            return []

        q = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        if q.shape[0] != self.dimension:
            raise ValueError(f"query dim {q.shape[0]} != store dim {self.dimension}")
        q = q / max(float(np.linalg.norm(q)), 1e-12)

        paper_set = {p for p in (paper_ids or []) if p}
        source_set = {s for s in (sources or []) if s}
        section_set = {s for s in (sections or []) if s}
        use_filter = bool(paper_set or source_set or section_set)

        if use_filter:
            return self._search_filtered(
                q, top_k, paper_set, source_set, section_set
            )

        k = min(max(top_k * 3, top_k), len(self._records))
        scores, indices = self._index.search(q.reshape(1, -1), k)
        results: list[RetrievalResult] = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0:
                continue
            record = self._records[int(idx)]
            if record.metadata.chunk_type == "reference" or (
                (record.metadata.section_id or "") == "References"
            ):
                continue
            results.append(
                RetrievalResult(record=record, score=float(score))
            )
            if len(results) >= top_k:
                break
        return results

    def _search_filtered(
        self,
        query: np.ndarray,
        top_k: int,
        paper_ids: set[str],
        sources: set[str],
        sections: set[str],
    ) -> list[RetrievalResult]:
        assert self._vectors is not None
        hits: list[RetrievalResult] = []
        for i, record in enumerate(self._records):
            meta = record.metadata
            if meta.chunk_type == "reference" or (
                (meta.section_id or "") == "References"
            ):
                continue
            if paper_ids and meta.paper_id not in paper_ids:
                continue
            if sources and meta.source not in sources:
                continue
            if sections and meta.section_id not in sections:
                continue
            score = float(np.dot(self._vectors[i], query))
            hits.append(RetrievalResult(record=record, score=score))

        hits.sort(key=lambda r: r.score, reverse=True)
        return hits[:top_k]

    def expand_hits(
        self,
        hits: Sequence[RetrievalResult],
        *,
        neighbor_window: int = 1,
    ) -> list[RetrievalResult]:
        """Expand each hit with previous/next chunks from the same paper+section."""
        if neighbor_window <= 0 or not hits:
            return list(hits)

        groups: dict[tuple[str, str], list[ChunkRecord]] = {}
        for record in self._records:
            key = (
                record.metadata.paper_id or record.metadata.source,
                record.metadata.section_id,
            )
            groups.setdefault(key, []).append(record)
        for key in groups:
            groups[key].sort(key=lambda r: (r.start, r.id))

        expanded: list[RetrievalResult] = []
        for hit in hits:
            meta = hit.record.metadata
            key = (
                meta.paper_id or meta.source,
                meta.section_id,
            )
            group = groups.get(key, [])
            if not group:
                expanded.append(hit)
                continue

            idx = next((i for i, r in enumerate(group) if r.id == hit.record.id), None)
            if idx is None:
                expanded.append(hit)
                continue

            lo = max(0, idx - neighbor_window)
            hi = min(len(group), idx + neighbor_window + 1)
            window = group[lo:hi]
            merged = "\n\n".join(r.content.strip() for r in window if r.content.strip())
            new_record = ChunkRecord(
                id=hit.record.id,
                content=merged or hit.record.content,
                metadata=hit.record.metadata,
                start=window[0].start,
                end=window[-1].end,
            )
            expanded.append(RetrievalResult(record=new_record, score=hit.score))
        return expanded

    def save(self, directory: str | Path) -> None:
        """Persist FAISS index + vectors + chunk records to a directory."""
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(path / "index.faiss"))
        if self._vectors is not None:
            np.save(path / "vectors.npy", self._vectors)
        records = [r.to_dict() for r in self._records]
        (path / "records.json").write_text(
            json.dumps(records, ensure_ascii=False),
            encoding="utf-8",
        )
        (path / "meta.json").write_text(
            json.dumps(
                {
                    "dimension": self.dimension,
                    "count": len(self._records),
                    "schema_version": INDEX_SCHEMA_VERSION,
                }
            ),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, directory: str | Path) -> "FaissVectorStore":
        path = Path(directory)
        meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        version = int(meta.get("schema_version") or 1)
        if version < INDEX_SCHEMA_VERSION:
            raise ValueError(
                f"index schema {version} < {INDEX_SCHEMA_VERSION}; rebuild required"
            )
        store = cls(dimension=int(meta["dimension"]))
        store._index = faiss.read_index(str(path / "index.faiss"))
        vectors_path = path / "vectors.npy"
        if vectors_path.exists():
            store._vectors = np.load(vectors_path).astype(np.float32)
        raw_records = json.loads((path / "records.json").read_text(encoding="utf-8"))
        store._records = [_record_from_dict(r) for r in raw_records]
        return store


def _record_from_dict(data: dict) -> ChunkRecord:
    meta = data.get("metadata") or {}
    section_id = str(
        meta.get("section_id") or meta.get("title") or "Body"
    ).strip() or "Body"
    from app.chunk.chunk_record import normalize_section

    section_id = normalize_section(section_id)
    page_start = meta.get("page_start", meta.get("page"))
    page_end = meta.get("page_end", page_start)
    paper_id = str(meta.get("paper_id") or "").strip()
    if not paper_id:
        # Legacy indexes: derive a stable-ish id from source filename
        paper_id = str(meta.get("source") or data.get("id") or "unknown")
    return ChunkRecord(
        id=str(data["id"]),
        content=str(data.get("content") or ""),
        metadata=ChunkMetadata(
            paper_id=paper_id,
            section_id=section_id,
            source=str(meta.get("source") or ""),
            raw_heading=str(
                meta.get("raw_heading") or meta.get("title") or section_id
            ),
            subsection=str(meta.get("subsection") or ""),
            page_start=int(page_start) if page_start is not None else None,
            page_end=int(page_end) if page_end is not None else None,
            chunk_type=str(meta.get("chunk_type") or "text"),
            level=int(meta.get("level") or 1),
        ),
        start=int(data.get("start") or 0),
        end=int(data.get("end") or 0),
    )
