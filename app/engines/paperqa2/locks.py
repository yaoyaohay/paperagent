"""Cross-process file locks + non-blocking async acquisition.

Important: never call blocking ``FileLock.acquire()`` directly on the asyncio
event loop while another coroutine holds the lock across ``await`` — that
deadlocks a single-process multi-task ingest. Acquisition/release run in a
worker thread via ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import AsyncIterator, Iterator

from filelock import FileLock, Timeout

from app.engines.paperqa2.constants import LOCK_NAME


class LockTimeoutError(TimeoutError):
    """Raised when a Docs file lock cannot be acquired in time."""


def user_docs_lock_path(pqa_dir: Path) -> Path:
    pqa_dir.mkdir(parents=True, exist_ok=True)
    return pqa_dir / LOCK_NAME


def paper_lock_path(pqa_dir: Path, paper_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in paper_id)
    locks = pqa_dir / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    return locks / f"{safe}.lock"


@contextmanager
def acquire_file_lock(
    path: Path, *, timeout: float = 120.0
) -> Iterator[FileLock]:
    """Sync context manager for non-async callers (e.g. pickle save/load)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(path), timeout=timeout)
    try:
        lock.acquire()
    except Timeout as exc:
        raise LockTimeoutError(
            f"Timed out after {timeout}s waiting for lock {path}"
        ) from exc
    try:
        yield lock
    finally:
        if lock.is_locked:
            lock.release()


@asynccontextmanager
async def acquire_file_lock_async(
    path: Path, *, timeout: float = 120.0
) -> AsyncIterator[FileLock]:
    """Async-safe file lock: acquire/release in threads so the loop can progress."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(path), timeout=timeout)

    def _acquire() -> None:
        try:
            lock.acquire()
        except Timeout as exc:
            raise LockTimeoutError(
                f"Timed out after {timeout}s waiting for lock {path}"
            ) from exc

    await asyncio.to_thread(_acquire)
    try:
        yield lock
    finally:
        if lock.is_locked:
            await asyncio.to_thread(lock.release)
