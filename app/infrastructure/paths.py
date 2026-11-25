"""Project data directories — prefer PA_DATA_PATH (pa_data/), fallback data/."""

from __future__ import annotations

from pathlib import Path

from app.utils.config import ROOT, get_backend_settings


def _root_data_dir() -> Path:
    try:
        return get_backend_settings().pa_data_path
    except Exception:  # noqa: BLE001
        return ROOT / "pa_data"


DATA_DIR = _root_data_dir()
PAPERS_DIR = DATA_DIR / "papers"
INDEX_DIR = DATA_DIR / "index"
REPORTS_DIR = DATA_DIR / "reports"
DB_PATH = DATA_DIR / "paperagent.db"


def refresh_paths() -> None:
    """Reload path globals after env changes (tests)."""
    global DATA_DIR, PAPERS_DIR, INDEX_DIR, REPORTS_DIR
    DATA_DIR = _root_data_dir()
    PAPERS_DIR = DATA_DIR / "papers"
    INDEX_DIR = DATA_DIR / "index"
    REPORTS_DIR = DATA_DIR / "reports"


def ensure_data_dirs() -> None:
    refresh_paths()
    for path in (DATA_DIR, PAPERS_DIR, INDEX_DIR, REPORTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
