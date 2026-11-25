"""Retriever — dense FAISS + optional BM25 hybrid (RRF) + rule rerank."""

from __future__ import annotations

from typing import Sequence

from app.chunk.chunk_record import ChunkRecord
from app.database.faiss_store import FaissVectorStore
from app.database.results import RetrievalResult
from app.embedding.embedder import Embedder
from app.rag.bm25 import BM25Index
from app.rag.rerank import rule_rerank


def rrf_fuse(
    ranked_lists: Sequence[Sequence[RetrievalResult]],
    *,
    k: int = 60,
    top_k: int = 5,
) -> list[RetrievalResult]:
    """Reciprocal Rank Fusion over multiple hit lists."""
    scores: dict[str, float] = {}
    best: dict[str, RetrievalResult] = {}
    for hits in ranked_lists:
        for rank, hit in enumerate(hits):
            rid = hit.record.id
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (k + rank + 1)
            prev = best.get(rid)
            if prev is None or hit.score > prev.score:
                best[rid] = hit
    ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    out: list[RetrievalResult] = []
    for rid, fused in ordered[:top_k]:
        hit = best[rid]
        out.append(RetrievalResult(record=hit.record, score=float(fused)))
    return out


class Retriever:
    """Orchestration: Embedder + FaissVectorStore + BM25 hybrid + rule rerank."""

    def __init__(
        self,
        embedder: Embedder | None = None,
        store: FaissVectorStore | None = None,
        *,
        use_bm25: bool = True,
    ) -> None:
        self.embedder = embedder or Embedder()
        self.store = store
        self.use_bm25 = use_bm25
        self._ready = store is not None
        self._bm25: BM25Index | None = None
        self._bm25_ids: list[str] = []

    def _ensure_store(self) -> FaissVectorStore:
        if self.store is None:
            raise RuntimeError("Vector store is not initialized. Call index_records() first.")
        return self.store

    def _rebuild_bm25(self) -> None:
        store = self.store
        if store is None or len(store) == 0:
            self._bm25 = None
            self._bm25_ids = []
            return
        records = list(store._records)  # noqa: SLF001 — same-process index view
        self._bm25_ids = [r.id for r in records]
        self._bm25 = BM25Index([r.content for r in records])

    def index_records(self, records: Sequence[ChunkRecord]) -> int:
        """Embed and add chunk records into the FAISS store (skip References)."""
        keep = [r for r in records if not r.is_reference]
        if not keep:
            return 0
        vectors = self.embedder.embed_records(keep)
        if self.store is None:
            self.store = FaissVectorStore(dimension=int(vectors.shape[1]))
        self.store.add(keep, vectors)
        self._ready = True
        if self.use_bm25:
            self._rebuild_bm25()
        return len(keep)

    def _bm25_hits(
        self,
        query: str,
        *,
        top_k: int,
        paper_ids: Sequence[str] | None,
        sources: Sequence[str] | None,
        sections: Sequence[str] | None,
    ) -> list[RetrievalResult]:
        store = self._ensure_store()
        if self._bm25 is None or len(self._bm25_ids) != len(store):
            self._rebuild_bm25()
        if self._bm25 is None:
            return []

        paper_set = {str(x) for x in paper_ids} if paper_ids else None
        source_set = {str(x) for x in sources} if sources else None
        section_set = {str(x) for x in sections} if sections else None

        scores = self._bm25.score(query)
        ranked: list[tuple[float, int]] = []
        for i, score in enumerate(scores):
            if score <= 0:
                continue
            rec = store._records[i]  # noqa: SLF001
            meta = rec.metadata
            if paper_set is not None and str(meta.paper_id) not in paper_set:
                continue
            if source_set is not None and meta.source not in source_set:
                continue
            if section_set is not None and meta.section_id not in section_set:
                continue
            ranked.append((float(score), i))
        ranked.sort(key=lambda x: x[0], reverse=True)
        out: list[RetrievalResult] = []
        for score, i in ranked[:top_k]:
            out.append(RetrievalResult(record=store._records[i], score=score))  # noqa: SLF001
        return out

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        paper_ids: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        sections: Sequence[str] | None = None,
        expand_neighbors: int = 0,
        use_rerank: bool = True,
        use_hybrid: bool | None = None,
    ) -> list[RetrievalResult]:
        store = self._ensure_store()
        query_vec = self.embedder.embed(query)
        fetch_k = max(top_k * 4, top_k) if use_rerank else top_k
        dense = store.search(
            query_vec,
            top_k=fetch_k,
            paper_ids=paper_ids,
            sources=sources,
            sections=sections,
        )

        hybrid = self.use_bm25 if use_hybrid is None else use_hybrid
        if hybrid:
            sparse = self._bm25_hits(
                query,
                top_k=fetch_k,
                paper_ids=paper_ids,
                sources=sources,
                sections=sections,
            )
            if sparse:
                hits = rrf_fuse([dense, sparse], top_k=fetch_k)
            else:
                hits = dense
        else:
            hits = dense

        if use_rerank:
            hits = rule_rerank(hits, query, preferred_sections=sections)[:top_k]
        else:
            hits = hits[:top_k]
        if expand_neighbors > 0:
            hits = store.expand_hits(hits, neighbor_window=expand_neighbors)
        return hits
