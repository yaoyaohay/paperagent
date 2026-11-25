"""Paper library: ingest PDFs, persist metadata + per-user FAISS index."""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path
from typing import Any

from app.database.faiss_store import INDEX_SCHEMA_VERSION
from app.domain.models import Paper
from app.infrastructure.pg_repository import PgRepository
from app.infrastructure.user_paths import UserPaths
from app.parser.pdf_parser import PDFParser
from app.rag.qa import index_pdf
from app.rag.retriever import Retriever
from app.services.paper_profile import extract_paper_profile
from app.utils.config import get_paperqa2_settings


class PaperLibrary:
    """Per-user paper index backed by Postgres + on-disk FAISS."""

    def __init__(self, user_id: int, repo: PgRepository | None = None) -> None:
        self.user_id = int(user_id)
        self.paths = UserPaths.for_user(self.user_id)
        self.repo = repo or PgRepository(self.user_id)
        self._retriever: Retriever | None = None
        self._lock = threading.Lock()
        self._ingest_lock = threading.Lock()
        self._index_loaded = False

    @property
    def retriever(self) -> Retriever:
        self._ensure_index_loaded()
        if self._retriever is None:
            self._retriever = Retriever()
        return self._retriever

    def _clear_index_files(self) -> None:
        for name in ("index.faiss", "vectors.npy", "records.json", "meta.json"):
            path = self.paths.index / name
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass

    def _schedule_reindex_all_ready(self) -> None:
        """Reset ready papers so they are re-chunked with the new schema."""
        for paper in self.repo.list_papers():
            if paper.status == "ready":
                self.repo.update_paper(paper.id, status="pending", error="reindex")

    def _ensure_index_loaded(self) -> None:
        if self._index_loaded:
            return
        with self._lock:
            if self._index_loaded:
                return
            meta_path = self.paths.index / "meta.json"
            if meta_path.exists() and self._retriever is None:
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    version = int(meta.get("schema_version") or 1)
                    if version < INDEX_SCHEMA_VERSION:
                        raise ValueError("stale index schema")
                    from app.database.faiss_store import FaissVectorStore

                    store = FaissVectorStore.load(self.paths.index)
                    self._retriever = Retriever(store=store)
                except Exception as exc:  # noqa: BLE001
                    print(
                        f"[PaperAgent] user={self.user_id} index rebuild required: {exc}"
                    )
                    self._clear_index_files()
                    self._retriever = Retriever()
                    self._schedule_reindex_all_ready()
            self._index_loaded = True

    def persist_index(self) -> None:
        retriever = self.retriever
        if retriever.store is None or len(retriever.store) == 0:
            return
        with self._lock:
            retriever.store.save(self.paths.index)

    def list_papers(self) -> list[Paper]:
        return self.repo.list_papers()

    def get_paper(self, paper_id: str) -> Paper | None:
        return self.repo.get_paper(paper_id)

    def paper_file_path(self, paper: Paper) -> Path:
        return self.paths.papers / f"{paper.id}.pdf"

    def save_upload(self, filename: str, content: bytes) -> Paper:
        safe_name = Path(filename).name
        paper = self.repo.create_paper(safe_name)
        dest = self.paper_file_path(paper)
        dest.write_bytes(content)
        return paper

    def ingest_paper(self, paper_id: str) -> Paper:
        with self._ingest_lock:
            return self._ingest_paper_unlocked(paper_id)

    def _ingest_paper_unlocked(self, paper_id: str) -> Paper:
        paper = self.repo.get_paper(paper_id)
        if paper is None:
            raise ValueError(f"Unknown paper: {paper_id}")

        path = self.paper_file_path(paper)
        if not path.exists():
            failed = self.repo.update_paper(
                paper_id, status="failed", error=f"PDF missing: {path}"
            )
            assert failed is not None
            return failed

        self.repo.update_paper(paper_id, status="parsing", error="")
        try:
            work_path = self.paths.papers / paper.filename
            if work_path.resolve() != path.resolve():
                shutil.copy2(path, work_path)

            profile_title = paper.title
            sample = ""
            try:
                parser = PDFParser(work_path)
                try:
                    sample = parser.full_text or ""
                    meta_title = str((parser.metadata or {}).get("title") or "").strip()
                    if meta_title and len(meta_title) > 5:
                        profile_title = meta_title
                finally:
                    parser.close()
            except Exception:  # noqa: BLE001
                sample = ""

            profile = extract_paper_profile(
                filename=paper.filename,
                title=profile_title,
                text_sample=sample,
            )

            # Replace prior vectors for this paper_id (re-ingest / schema rebuild)
            store = self.retriever.store
            if store is not None:
                store.remove_paper_ids([paper.id])

            records = index_pdf(
                str(work_path), self.retriever, paper_id=paper.id
            )
            self.persist_index()

            # Stage-2A: optional PaperQA2 bypass (idempotent; never deletes FAISS)
            pqa_meta = self._maybe_ingest_paperqa2(
                paper_id=paper.id,
                pdf_path=path if path.exists() else work_path,
                docname=str(profile.get("short_name") or Path(paper.filename).stem),
                filename=paper.filename,
            )
            if pqa_meta:
                profile = {**profile, "pqa": pqa_meta}

            updated = self.repo.update_paper(
                paper_id,
                status="ready",
                chunk_count=len(records),
                error="",
                title=profile.get("display_title") or profile_title,
                meta=profile,
            )
            assert updated is not None
            return updated
        except Exception as exc:  # noqa: BLE001
            failed = self.repo.update_paper(
                paper_id, status="failed", error=str(exc)
            )
            assert failed is not None
            return failed

    def _pqa_engine_enabled(self) -> bool:
        """True when Ask and/or Compare (or global) needs PaperQA2 Docs."""
        s = get_paperqa2_settings()
        modes = {s.engine, s.ask_engine, s.compare_engine}
        return bool(modes & {"paperqa2", "dual"})

    def _maybe_ingest_paperqa2(
        self,
        *,
        paper_id: str,
        pdf_path: Path,
        docname: str,
        filename: str,
    ) -> dict[str, Any] | None:
        """Bypass ingest into per-user PaperQA2 Docs. Failures are logged, not fatal.

        When ``PAPERAGENT_ENGINE=legacy``, this is a no-op so production FAISS
        path is unchanged. Cache hits skip re-parse (idempotent).
        """
        if not self._pqa_engine_enabled():
            return None
        try:
            from app.engines.paperqa2.async_utils import run_sync
            from app.engines.paperqa2.interface import get_paperqa2_engine

            engine = get_paperqa2_engine(self.user_id, reset=False)
            # Embedding-only settings for ingest (no DeepSeek call required)
            if engine._settings is None:  # noqa: SLF001
                from app.engines.paperqa2.settings_factory import UserLLMConfig

                engine.bind_user_llm(
                    UserLLMConfig(
                        user_id=self.user_id,
                        api_key="unused-for-ingest-embedding",
                        base_url="https://api.deepseek.com",
                        model_id="deepseek-v4-flash",
                    ),
                    evidence_skip_summary=True,
                )
            result = run_sync(
                engine.ingest_pdf(
                    pdf_path,
                    paper_id=paper_id,
                    docname=docname,
                    citation=f"{docname} ({filename})",
                )
            )
            print(
                f"[PaperAgent][PQA] ingest user={self.user_id} paper_id={paper_id} "
                f"cache_hit={result.cache_hit} n_texts={result.n_texts} "
                f"reindexed={result.reindexed}",
                flush=True,
            )
            return {
                "dockey": result.dockey,
                "docname": result.docname,
                "content_hash": result.content_hash,
                "file_md5": result.file_md5,
                "n_texts": result.n_texts,
                "cache_hit": result.cache_hit,
                "reindexed": result.reindexed,
                "engine": "paperqa2",
                "engine_version": get_paperqa2_settings().pinned_version,
            }
        except Exception as exc:  # noqa: BLE001
            print(
                f"[PaperAgent] user={self.user_id} paperqa2 bypass ingest "
                f"failed for {paper_id}: {exc}"
            )
            return {"error": str(exc), "engine": "paperqa2"}

    def ensure_paperqa2_ready(
        self, paper_ids: list[str], *, force: bool = False
    ) -> None:
        """Ensure selected papers exist in the user's PaperQA2 Docs cache.

        ``force=True`` runs even when global ``PAPERAGENT_ENGINE=legacy``
        (needed when Compare uses ``PAPERAGENT_COMPARE_ENGINE=paperqa2``).
        """
        if not force and not self._pqa_engine_enabled():
            return
        from app.engines.paperqa2.async_utils import run_sync
        from app.engines.paperqa2.interface import get_paperqa2_engine

        engine = get_paperqa2_engine(self.user_id, reset=False)
        if engine._settings is None:  # noqa: SLF001
            from app.engines.paperqa2.settings_factory import UserLLMConfig

            engine.bind_user_llm(
                UserLLMConfig(
                    user_id=self.user_id,
                    api_key="unused-for-ingest-embedding",
                    base_url="https://api.deepseek.com",
                    model_id="deepseek-v4-flash",
                ),
                evidence_skip_summary=True,
            )

        for pid in paper_ids:
            paper = self.repo.get_paper(pid)
            if paper is None:
                raise ValueError(f"Unknown paper: {pid}")
            if engine.is_paper_indexed(pid):
                # Still verify content hash via ingest (cache hit if unchanged)
                path = self.paper_file_path(paper)
                if path.exists():
                    run_sync(
                        engine.ingest_pdf(
                            path,
                            paper_id=pid,
                            docname=str(
                                (paper.meta or {}).get("short_name")
                                or Path(paper.filename).stem
                            ),
                            citation=f"{paper.filename}",
                        )
                    )
                continue
            path = self.paper_file_path(paper)
            if not path.exists():
                raise RuntimeError(f"PDF missing for PaperQA2 ingest: {pid}")
            run_sync(
                engine.ingest_pdf(
                    path,
                    paper_id=pid,
                    docname=str(
                        (paper.meta or {}).get("short_name")
                        or Path(paper.filename).stem
                    ),
                    citation=f"{paper.filename}",
                )
            )

    def index_schema_ok(self) -> bool:
        """True if on-disk index is missing (empty) or matches INDEX_SCHEMA_VERSION."""
        meta_path = self.paths.index / "meta.json"
        if not meta_path.exists():
            return True
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return int(meta.get("schema_version") or 1) >= INDEX_SCHEMA_VERSION
        except Exception:  # noqa: BLE001
            return False

    def paper_in_index(self, paper_id: str) -> bool:
        store = self.retriever.store
        if store is None:
            return False
        return store.has_paper_id(paper_id)

    def source_in_index(self, filename: str) -> bool:
        """Legacy filename check — prefer paper_in_index."""
        store = self.retriever.store
        if store is None:
            return False
        return any(r.metadata.source == filename for r in store._records)

    def ensure_ready(self, paper_ids: list[str]) -> list[Paper]:
        papers: list[Paper] = []
        schema_ok = self.index_schema_ok()
        for pid in paper_ids:
            paper = self.repo.get_paper(pid)
            if paper is None:
                raise ValueError(f"Unknown paper: {pid}")
            needs_ingest = (
                paper.status != "ready"
                or not schema_ok
                or not self.paper_in_index(paper.id)
            )
            if needs_ingest:
                paper = self.ingest_paper(pid)
                schema_ok = self.index_schema_ok()
            if paper.status != "ready":
                raise RuntimeError(
                    f"Paper not ready: {paper.filename} ({paper.error or paper.status})"
                )
            papers.append(paper)
        # Stage-2A: when Ask uses PaperQA2, make sure Docs cache is warm
        if self._pqa_engine_enabled():
            self.ensure_paperqa2_ready([p.id for p in papers])
        return papers


_libraries: dict[int, PaperLibrary] = {}
_library_lock = threading.Lock()


def get_library(user_id: int) -> PaperLibrary:
    uid = int(user_id)
    lib = _libraries.get(uid)
    if lib is not None:
        return lib
    with _library_lock:
        lib = _libraries.get(uid)
        if lib is None:
            lib = PaperLibrary(uid)
            _libraries[uid] = lib
        return lib
