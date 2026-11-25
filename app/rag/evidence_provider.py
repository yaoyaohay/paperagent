"""Pluggable Compare evidence providers (legacy FAISS vs PaperQA2).

Both paths emit ``RetrievalResult`` so ``format_evidence_detailed`` /
``hits_to_citations`` stay unchanged. PaperQA2 never generates the Compare
report here — retrieval only.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence

from app.chunk.chunk_record import ChunkMetadata, ChunkRecord
from app.database.results import RetrievalResult
from app.engines.paperqa2.types import EvidenceItem


@dataclass
class EvidenceGatherStats:
    engine: str
    calls: list[dict[str, Any]] = field(default_factory=list)
    total_hits: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "total_hits": self.total_hits,
            "n_calls": len(self.calls),
            "calls": list(self.calls),
            "errors": list(self.errors),
        }


def evidence_item_to_retrieval_result(item: EvidenceItem) -> RetrievalResult:
    """Map PaperQA2 EvidenceItem → legacy RetrievalResult (Citation-compatible)."""
    # Prefer stable fingerprint; fall back to ephemeral context id.
    rid = (item.source_text_id or item.context_id or "").strip() or f"pqa-{item.index}"
    section = (item.section or item.text_name or "Body").strip() or "Body"
    source = (item.source or item.docname or item.paper_id or "").strip()
    content = (item.raw_text or item.snippet or item.context_summary or "").strip()
    # Do not invent pages — leave None when unresolved.
    page_start = item.page_start if item.page_start is not None else item.page
    page_end = item.page_end if item.page_end is not None else page_start
    meta = ChunkMetadata(
        paper_id=str(item.paper_id or ""),
        section_id=section[:120],
        source=source,
        raw_heading=item.text_name or "",
        subsection="" if item.location_status == "exact" else "unresolved",
        page_start=page_start,
        page_end=page_end,
        chunk_type="text",
        level=1,
    )
    record = ChunkRecord(id=rid, content=content, metadata=meta)
    return RetrievalResult(record=record, score=float(item.score or 0.0))


def evidence_items_to_retrieval_results(
    items: Sequence[EvidenceItem],
) -> list[RetrievalResult]:
    return [evidence_item_to_retrieval_result(i) for i in items]


class CompareEvidenceProvider(Protocol):
    def gather(
        self,
        papers: Sequence[str],
        dimensions: Sequence[dict[str, Any]],
        *,
        paper_ids: Sequence[str],
        top_k_per_paper: int = 4,
    ) -> list[RetrievalResult]:
        ...


class LegacyCompareEvidenceProvider:
    """Existing FAISS + BM25 path via PaperComparer.gather_evidence_legacy."""

    def __init__(self, comparer: Any) -> None:
        self._comparer = comparer
        self.stats = EvidenceGatherStats(engine="legacy")

    def gather(
        self,
        papers: Sequence[str],
        dimensions: Sequence[dict[str, Any]],
        *,
        paper_ids: Sequence[str],
        top_k_per_paper: int = 4,
    ) -> list[RetrievalResult]:
        t0 = time.perf_counter()
        hits = self._comparer.gather_evidence_legacy(
            papers,
            dimensions,
            paper_ids=paper_ids,
            top_k_per_paper=top_k_per_paper,
        )
        elapsed = round(time.perf_counter() - t0, 3)
        self.stats.total_hits = len(hits)
        self.stats.calls.append(
            {
                "mode": "legacy_batch",
                "seconds": elapsed,
                "hits": len(hits),
                "n_papers": len(papers),
                "n_dims": len(dimensions),
            }
        )
        print(
            f"[PaperAgent][Compare][legacy] hits={len(hits)} "
            f"papers={len(papers)} dims={len(dimensions)} seconds={elapsed}",
            flush=True,
        )
        return hits


class PaperQA2CompareEvidenceProvider:
    """Per (paper_id × dimension) scoped ``Docs.aget_evidence``."""

    def __init__(self, user_id: int) -> None:
        self.user_id = int(user_id)
        self.stats = EvidenceGatherStats(engine="paperqa2")

    def gather(
        self,
        papers: Sequence[str],
        dimensions: Sequence[dict[str, Any]],
        *,
        paper_ids: Sequence[str],
        top_k_per_paper: int = 4,
    ) -> list[RetrievalResult]:
        from app.engines.paperqa2.async_utils import run_sync
        from app.engines.paperqa2.interface import get_paperqa2_engine

        if len(papers) != len(paper_ids):
            raise ValueError("paper_ids must align 1:1 with papers")

        engine = get_paperqa2_engine(self.user_id, reset=False)
        # Evidence-only: skip expensive per-chunk summaries; Compare LLM synthesizes.
        engine.bind_from_model_configs(role="compare", evidence_skip_summary=True)

        seen: set[str] = set()
        hits: list[RetrievalResult] = []

        for dim in dimensions:
            query = str(dim.get("query") or dim.get("title") or "").strip()
            dim_key = str(dim.get("key") or dim.get("title") or "dim")
            if not query:
                continue
            for paper, pid in zip(papers, paper_ids):
                pid_s = str(pid)
                t0 = time.perf_counter()
                call: dict[str, Any] = {
                    "paper_id": pid_s,
                    "paper": paper,
                    "dim": dim_key,
                    "query": query[:120],
                }
                try:
                    items = run_sync(
                        engine.gather_evidence(query, paper_ids=[pid_s])
                    )
                    # Hard scope: drop anything not belonging to this paper
                    scoped = [i for i in items if str(i.paper_id) == pid_s]
                    leaked = len(items) - len(scoped)
                    if leaked:
                        msg = (
                            f"dropped {leaked} foreign evidence rows for "
                            f"paper_id={pid_s} dim={dim_key}"
                        )
                        self.stats.errors.append(msg)
                        print(f"[PaperAgent][Compare][PQA] WARN {msg}", flush=True)

                    # Cap per paper×dim similar to legacy top_k
                    scoped = scoped[: max(1, top_k_per_paper)]
                    added = 0
                    for item in scoped:
                        key = item.source_text_id or item.context_id or item.snippet[:64]
                        if key in seen:
                            continue
                        seen.add(key)
                        hits.append(evidence_item_to_retrieval_result(item))
                        added += 1
                    elapsed = round(time.perf_counter() - t0, 3)
                    call.update(
                        {
                            "seconds": elapsed,
                            "hits_raw": len(items),
                            "hits_kept": added,
                            "ok": True,
                        }
                    )
                    print(
                        f"[PaperAgent][Compare][PQA] paper={pid_s} dim={dim_key} "
                        f"hits={added} seconds={elapsed}",
                        flush=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    elapsed = round(time.perf_counter() - t0, 3)
                    err = f"paper={pid_s} dim={dim_key}: {exc}"
                    self.stats.errors.append(err)
                    call.update({"seconds": elapsed, "ok": False, "error": str(exc)})
                    print(f"[PaperAgent][Compare][PQA] ERROR {err}", flush=True)
                self.stats.calls.append(call)

        self.stats.total_hits = len(hits)
        return hits


def build_compare_evidence_provider(
    *,
    engine: str,
    comparer: Any,
    user_id: int | None,
) -> Any:
    mode = (engine or "paperqa2").strip().lower()
    # dual → PaperQA2 only (no silent legacy fallback; set ENGINE=legacy to roll back)
    if mode in {"paperqa2", "dual"}:
        if user_id is None:
            raise ValueError("user_id is required for PaperQA2 Compare evidence")
        return PaperQA2CompareEvidenceProvider(user_id)
    return LegacyCompareEvidenceProvider(comparer)
