"""Create PaperAgent-owned Postgres DB (if missing) and run create_all."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text

from app.db.session import get_engine, init_db, ping_db
from app.infrastructure.paths import DATA_DIR, ensure_data_dirs
from app.utils.config import get_backend_settings


def _ensure_database(database_url: str) -> None:
    """CREATE DATABASE if the target DB does not exist yet."""
    parsed = urlparse(database_url.replace("postgresql+psycopg", "postgresql", 1))
    db_name = (parsed.path or "").lstrip("/")
    if not db_name:
        raise SystemExit("DATABASE_URL missing database name")

    admin_url = database_url.rsplit("/", 1)[0] + "/postgres"
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": db_name},
        ).scalar()
        if exists:
            print(f"database exists: {db_name}")
            return
        # identifiers cannot be bound as params
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        print(f"created database: {db_name}")


def main() -> None:
    settings = get_backend_settings()
    print("DATABASE_URL =", settings.database_url.split("@")[-1])
    print("PA_DATA_PATH =", settings.pa_data_path)
    _ensure_database(settings.database_url)
    ensure_data_dirs()
    print("data dirs ok:", DATA_DIR)
    # Clear cached engine in case URL changed mid-process
    get_engine.cache_clear()
    ping_db()
    print("ping ok")
    init_db()
    print("create_all ok")
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' ORDER BY table_name"
            )
        ).fetchall()
    print("tables:", [r[0] for r in rows])


if __name__ == "__main__":
    main()
