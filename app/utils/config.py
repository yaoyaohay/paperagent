"""Load settings from project `.env` and optional `backend/.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
_ENV_PATH = ROOT / ".env"
_BACKEND_ENV_PATH = ROOT / "backend" / ".env"


def _load_env() -> None:
    # Existing OS env vars take precedence; fill missing keys from files.
    # backend/.env overrides root .env for DB/auth keys when both set via load order:
    # load root first, then backend with override=True for backend-specific keys only
    # → simpler: root first (override=False), backend second (override=True).
    load_dotenv(_ENV_PATH, override=False)
    if _BACKEND_ENV_PATH.exists():
        load_dotenv(_BACKEND_ENV_PATH, override=True)


_load_env()


@dataclass(frozen=True)
class Settings:
    """Legacy LLM settings (demo fallback until per-user model_configs is wired)."""

    openai_api_key: str
    openai_base_url: str
    openai_model: str
    embedding_model: str
    http_proxy: str

    @property
    def has_openai_key(self) -> bool:
        return bool(self.openai_api_key.strip())


@dataclass(frozen=True)
class BackendSettings:
    database_url: str
    secret_key: str
    algorithm: str
    access_token_expire_minutes: int
    debug: bool
    allowed_hosts: tuple[str, ...]
    pa_data_path: Path


@dataclass(frozen=True)
class PaperQA2Settings:
    """Adapter config. Demo default engine is PaperQA2.

    ``engine`` is the global default. Optional ``ask_engine`` / ``compare_engine``
    override Ask vs Compare independently (empty → inherit ``engine``).
    Set ``PAPERAGENT_ENGINE=legacy`` to roll back FAISS/BM25 paths.
    """

    engine: str  # legacy | paperqa2 | dual
    ask_engine: str  # resolved Ask mode
    compare_engine: str  # resolved Compare mode
    embedding: str
    chunk_chars: int
    overlap: int
    pinned_version: str


def _normalize_engine(raw: str | None, *, fallback: str = "paperqa2") -> str:
    mode = (raw or "").strip().lower() or fallback
    if mode not in {"legacy", "paperqa2", "dual"}:
        return fallback
    return mode


def get_settings() -> Settings:
    _load_env()
    return Settings(
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip(),
        embedding_model=os.getenv("PAPERAGENT_EMBEDDING_MODEL", "BAAI/bge-m3").strip(),
        http_proxy=os.getenv("PAPERAGENT_HTTP_PROXY", "").strip(),
    )


def get_backend_settings() -> BackendSettings:
    _load_env()
    hosts = tuple(
        h.strip()
        for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
        if h.strip()
    )
    raw_data = os.getenv("PA_DATA_PATH", "").strip()
    # Default to legacy ./data so existing PDFs/index keep working;
    # set PA_DATA_PATH to pa_data/ when you cut over the workspace.
    pa_data = Path(raw_data) if raw_data else (ROOT / "data")
    return BackendSettings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:123456@localhost:5432/paperagent_app",
        ).strip(),
        secret_key=os.getenv("SECRET_KEY", "dev-change-me-paperagent-secret").strip(),
        algorithm=os.getenv("ALGORITHM", "HS256").strip(),
        access_token_expire_minutes=int(
            os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30") or "30"
        ),
        debug=os.getenv("DEBUG", "True").strip().lower() in {"1", "true", "yes", "on"},
        allowed_hosts=hosts or ("localhost", "127.0.0.1"),
        pa_data_path=pa_data.resolve(),
    )


def get_paperqa2_settings() -> PaperQA2Settings:
    """PaperQA2 adapter knobs + optional per-path engine overrides."""
    _load_env()
    engine = _normalize_engine(os.getenv("PAPERAGENT_ENGINE"), fallback="paperqa2")
    # Unset / blank ASK|COMPARE vars inherit global engine (do not force legacy).
    ask_raw = os.getenv("PAPERAGENT_ASK_ENGINE")
    compare_raw = os.getenv("PAPERAGENT_COMPARE_ENGINE")
    ask_engine = _normalize_engine(ask_raw, fallback=engine)
    compare_engine = _normalize_engine(compare_raw, fallback=engine)
    return PaperQA2Settings(
        engine=engine,
        ask_engine=ask_engine,
        compare_engine=compare_engine,
        embedding=os.getenv(
            "PAPERAGENT_PQA_EMBEDDING",
            "st-sentence-transformers/all-MiniLM-L6-v2",
        ).strip(),
        chunk_chars=int(os.getenv("PAPERAGENT_PQA_CHUNK_CHARS", "4000") or "4000"),
        overlap=int(os.getenv("PAPERAGENT_PQA_OVERLAP", "200") or "200"),
        pinned_version=os.getenv("PAPER_QA_VERSION", "2026.8.12").strip()
        or "2026.8.12",
    )


def resolve_ask_engine(override: str | None = None) -> str:
    if override is not None and str(override).strip():
        return _normalize_engine(override, fallback="paperqa2")
    return get_paperqa2_settings().ask_engine


def resolve_compare_engine(override: str | None = None) -> str:
    if override is not None and str(override).strip():
        return _normalize_engine(override, fallback="paperqa2")
    return get_paperqa2_settings().compare_engine
