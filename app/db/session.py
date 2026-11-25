"""PostgreSQL engine / session helpers."""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.utils.config import get_backend_settings


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings = get_backend_settings()
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        future=True,
    )


def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables (dev mode). Import models so metadata is populated."""
    from app.db import models  # noqa: F401

    Base.metadata.create_all(bind=get_engine())
    _seed_system_config()


def _seed_system_config() -> None:
    from sqlalchemy import select

    from app.db.models import SystemConfig

    factory = get_session_factory()
    with factory() as db:
        existing = db.execute(select(SystemConfig).limit(1)).scalar_one_or_none()
        if existing is None:
            db.add(SystemConfig(is_allow_register=True))
            db.commit()




def ping_db() -> bool:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return True
