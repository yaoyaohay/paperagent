"""FastAPI app factory."""

from __future__ import annotations

import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes_auth import router as auth_router
from app.api.routes_comparisons import router as comparisons_router
from app.api.routes_papers import router as papers_router
from app.api.routes_research import router as research_router
from app.api.routes_settings import router as settings_router
from app.infrastructure.paths import ensure_data_dirs
from app.utils.config import ROOT


def _recover_stuck_papers() -> None:
    """Re-queue papers left in pending/parsing after a crash (per user)."""
    try:
        from app.infrastructure.pg_repository import list_stuck_paper_jobs
        from app.services.library import get_library

        for user_id, paper_id in list_stuck_paper_jobs():
            library = get_library(user_id)
            library.repo.update_paper(paper_id, status="pending", error="")
            try:
                library.ingest_paper(paper_id)
            except Exception as exc:  # noqa: BLE001
                library.repo.update_paper(paper_id, status="failed", error=str(exc))
    except Exception as exc:  # noqa: BLE001
        print(f"[PaperAgent] recover stuck papers skipped: {exc}")


def create_app() -> FastAPI:
    ensure_data_dirs()
    app = FastAPI(title="PaperAgent", version="0.6.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router, prefix="/api")
    app.include_router(papers_router, prefix="/api")
    app.include_router(comparisons_router, prefix="/api")
    app.include_router(research_router, prefix="/api")
    app.include_router(settings_router, prefix="/api")

    frontend = ROOT / "frontend"
    assets = frontend / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    if (frontend / "index.html").exists():

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(frontend / "index.html")

    @app.get("/api/health")
    def health() -> dict:
        payload: dict = {"status": "ok", "version": "0.6.0"}
        try:
            from app.db.session import ping_db
            from app.utils.config import get_backend_settings, get_paperqa2_settings

            ping_db()
            settings = get_backend_settings()
            pqa = get_paperqa2_settings()
            payload["database"] = "ok"
            payload["pa_data_path"] = str(settings.pa_data_path)
            payload["paperagent_engine"] = pqa.engine
            payload["paperagent_ask_engine"] = pqa.ask_engine
            payload["paperagent_compare_engine"] = pqa.compare_engine
            payload["paper_qa_version"] = pqa.pinned_version
        except Exception as exc:  # noqa: BLE001
            payload["database"] = f"error: {exc}"
        return payload

    @app.on_event("startup")
    def _on_startup() -> None:
        try:
            from app.db.session import init_db

            init_db()
        except Exception as exc:  # noqa: BLE001
            print(f"[PaperAgent] init_db failed: {exc}")
        threading.Thread(target=_recover_stuck_papers, daemon=True).start()

    return app


app = create_app()
