"""Stable PaperQA2 engine façade for future Ask/Compare wiring.

Business code should depend on ``PaperQA2Engine`` / DTOs only — not on
``paperqa.Docs`` / ``Context`` types.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from paperqa import Docs, Settings

from app.engines.paperqa2.constants import PINNED_PAPER_QA_VERSION
from app.engines.paperqa2.docs_store import (
    load_docs_if_compatible,
    new_docs,
    save_docs,
)
from app.engines.paperqa2.ask import AskResult, aquery_scoped
from app.engines.paperqa2.evidence import gather_evidence
from app.engines.paperqa2.ingest import file_md5, hard_delete_paper, hard_purge_rebuild, ingest_pdf
from app.engines.paperqa2.meta import build_expected_meta, load_meta, save_meta
from app.engines.paperqa2.scope import assert_docs_scoped
from app.engines.paperqa2.settings_factory import (
    UserLLMConfig,
    assert_pinned_version,
    make_user_settings,
    paperqa_settings_for_user,
)
from app.engines.paperqa2.types import EvidenceItem, IngestResult, ScopeReport
from app.infrastructure.user_paths import UserPaths
from app.utils.config import get_paperqa2_settings


class PaperQA2Engine:
    """Per-user engine handle: Docs cache under ``users/{id}/pqa/``."""

    def __init__(
        self,
        user_id: int,
        *,
        settings: Settings | None = None,
        paths: UserPaths | None = None,
    ) -> None:
        self.user_id = int(user_id)
        self.paths = paths or UserPaths.for_user(self.user_id)
        self.pqa_dir = self.paths.pqa
        self._settings = settings
        self._docs: Docs | None = None
        self._lock = asyncio.Lock()
        cfg = get_paperqa2_settings()
        self.embedding = cfg.embedding
        self.chunk_chars = cfg.chunk_chars
        self.overlap = cfg.overlap

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            raise RuntimeError(
                "PaperQA2Engine.settings not configured; call bind_settings() "
                "or construct with settings=..."
            )
        return self._settings

    def bind_settings(self, settings: Settings) -> None:
        self._settings = settings

    def bind_user_llm(self, cfg: UserLLMConfig, **kwargs) -> Settings:
        settings = make_user_settings(cfg, **kwargs)
        self._settings = settings
        return settings

    def bind_from_model_configs(
        self, *, role: str = "compare", evidence_skip_summary: bool = True
    ) -> Settings:
        settings = paperqa_settings_for_user(
            self.user_id, role=role, evidence_skip_summary=evidence_skip_summary
        )
        self._settings = settings
        return settings

    def _expected_meta(self, paper_hashes: dict[str, str] | None = None):
        return build_expected_meta(
            embedding=self.embedding,
            chunk_chars=self.chunk_chars,
            overlap=self.overlap,
            paper_hashes=paper_hashes,
        )

    async def load_or_create_docs(self) -> Docs:
        async with self._lock:
            if self._docs is not None:
                return self._docs
            docs = await asyncio.to_thread(
                load_docs_if_compatible,
                self.pqa_dir,
                embedding=self.embedding,
                chunk_chars=self.chunk_chars,
                overlap=self.overlap,
            )
            if docs is None:
                docs = new_docs(user_id=self.user_id)
            self._docs = docs
            return docs

    async def persist(self) -> Path:
        docs = await self.load_or_create_docs()
        hashes: dict[str, str] = {}
        meta_existing = load_meta(self.pqa_dir)
        if meta_existing:
            hashes.update(meta_existing.paper_hashes)
        for dockey, doc in docs.docs.items():
            ch = getattr(doc, "content_hash", None)
            if ch:
                hashes[str(dockey)] = str(ch)
        meta = self._expected_meta(hashes)
        meta.updated_at = datetime.now(timezone.utc).isoformat()
        path = await asyncio.to_thread(save_docs, docs, self.pqa_dir, meta=meta)
        return path

    async def ingest_pdf(
        self,
        pdf_path: Path | str,
        *,
        paper_id: str,
        docname: str,
        citation: str | None = None,
        force_reindex: bool = False,
    ) -> IngestResult:
        docs = await self.load_or_create_docs()
        cite = citation or f"{docname}, uploaded PDF"
        result = await ingest_pdf(
            docs,
            pdf_path=Path(pdf_path),
            paper_id=paper_id,
            docname=docname,
            citation=cite,
            settings=self.settings,
            pqa_dir=self.pqa_dir,
            force_reindex=force_reindex,
        )
        await self.persist()
        return result

    async def delete_paper(self, paper_id: str) -> None:
        docs = await self.load_or_create_docs()
        hard_delete_paper(docs, paper_id)
        await hard_purge_rebuild(docs)
        await self.persist()

    async def gather_evidence(
        self,
        question: str,
        *,
        paper_ids: Sequence[str] | None = None,
    ) -> list[EvidenceItem]:
        docs = await self.load_or_create_docs()
        return await gather_evidence(
            docs,
            question,
            settings=self.settings,
            paper_ids=paper_ids,
        )

    async def aquery_papers(
        self,
        question: str,
        *,
        paper_ids: Sequence[str],
    ) -> AskResult:
        """Answer over selected papers via scoped ``Docs.aquery`` (Stage-2A Ask)."""
        docs = await self.load_or_create_docs()
        return await aquery_scoped(
            docs,
            question,
            settings=self.settings,
            paper_ids=paper_ids,
        )

    def is_paper_indexed(self, paper_id: str) -> bool:
        if self._docs is None:
            from app.engines.paperqa2.docs_store import load_docs_if_compatible

            docs = load_docs_if_compatible(
                self.pqa_dir,
                embedding=self.embedding,
                chunk_chars=self.chunk_chars,
                overlap=self.overlap,
            )
            if docs is None:
                return False
            self._docs = docs
        return paper_id in self._docs.docs and paper_id not in {
            str(x) for x in self._docs.deleted_dockeys
        }

    def scope_report(self, paper_ids: Sequence[str]) -> ScopeReport:
        if self._docs is None:
            raise RuntimeError("Docs not loaded")
        return assert_docs_scoped(self._docs, paper_ids)

    def paper_file_md5(self, pdf_path: Path | str) -> str:
        return file_md5(Path(pdf_path))


_engines: dict[int, PaperQA2Engine] = {}


def get_paperqa2_engine(
    user_id: int,
    *,
    settings: Settings | None = None,
    reset: bool = False,
) -> PaperQA2Engine:
    """Process-local engine cache (each instance still uses per-user disk + locks)."""
    uid = int(user_id)
    if reset or uid not in _engines:
        _engines[uid] = PaperQA2Engine(uid, settings=settings)
    elif settings is not None:
        _engines[uid].bind_settings(settings)
    return _engines[uid]


def verify_runtime() -> dict:
    """Smoke check for Stage-1 deployment."""
    ver = assert_pinned_version()
    return {
        "ok": True,
        "paper_qa_version": ver,
        "pinned": PINNED_PAPER_QA_VERSION,
    }
