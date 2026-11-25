"""PDF ingest with dockey=paper_id, content-change reindex, per-paper locks."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from paperqa import Docs, Settings

from app.engines.paperqa2.locks import acquire_file_lock_async, paper_lock_path
from app.engines.paperqa2.types import IngestResult


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hard_delete_paper(docs: Docs, paper_id: str) -> None:
    if paper_id in docs.docs:
        docs.delete(dockey=paper_id)


async def hard_purge_rebuild(docs: Docs) -> None:
    from paperqa.llms import NumpyVectorStore

    store = NumpyVectorStore()
    if docs.texts:
        if any(t.embedding is None for t in docs.texts):
            raise RuntimeError("Cannot rebuild index: missing embeddings")
        await store.add_texts_and_embeddings(docs.texts)
    docs.texts_index = store
    docs.deleted_dockeys.clear()


async def ingest_pdf(
    docs: Docs,
    *,
    pdf_path: Path,
    paper_id: str,
    docname: str,
    citation: str,
    settings: Settings,
    pqa_dir: Path | None = None,
    force_reindex: bool = False,
) -> IngestResult:
    """Add or refresh one PDF. Serializes on ``paper_id`` when ``pqa_dir`` given."""

    async def _run() -> IngestResult:
        pdf_path_resolved = Path(pdf_path)
        if not pdf_path_resolved.exists():
            raise FileNotFoundError(pdf_path_resolved)
        md5 = file_md5(pdf_path_resolved)
        existing = docs.docs.get(paper_id)
        existing_hash = getattr(existing, "content_hash", None) if existing else None
        reindexed = False

        if existing is not None and force_reindex:
            hard_delete_paper(docs, paper_id)
            await hard_purge_rebuild(docs)
            reindexed = True
        elif existing is not None and existing_hash and existing_hash != md5:
            # content changed — PaperQA2 will cache-hit unless we delete first
            hard_delete_paper(docs, paper_id)
            await hard_purge_rebuild(docs)
            reindexed = True

        result = await docs.aadd(
            pdf_path_resolved,
            citation=citation,
            docname=docname,
            dockey=paper_id,
            settings=settings,
        )
        doc = docs.docs.get(paper_id)
        n_texts = sum(1 for t in docs.texts if str(t.doc.dockey) == paper_id)
        embeddings_ready = all(
            t.embedding is not None
            for t in docs.texts
            if str(t.doc.dockey) == paper_id
        )
        return IngestResult(
            paper_id=paper_id,
            dockey=getattr(doc, "dockey", None) if doc else None,
            docname=getattr(doc, "docname", None) if doc else None,
            content_hash=getattr(doc, "content_hash", None) if doc else None,
            file_md5=md5,
            n_texts=n_texts,
            cache_hit=result is None and not reindexed,
            embeddings_ready=embeddings_ready,
            aadd_return=result,
            reindexed=reindexed,
            meta={"ingested_at": datetime.now(timezone.utc).isoformat()},
        )

    if pqa_dir is None:
        return await _run()
    async with acquire_file_lock_async(paper_lock_path(Path(pqa_dir), paper_id)):
        return await _run()
