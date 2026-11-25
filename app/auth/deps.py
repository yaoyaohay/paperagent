"""FastAPI auth dependencies."""

from __future__ import annotations

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import decode_access_token
from app.db.models import User
from app.db.session import get_session_factory

_bearer = HTTPBearer(auto_error=False)


def get_db_session() -> Session:
    return get_session_factory()()


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> User:
    if creds is None or not creds.credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = decode_access_token(creds.credentials)
        user_id = int(payload.get("sub") or 0)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    db = get_db_session()
    try:
        user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
        if user is None or user.is_active is False:
            raise HTTPException(status_code=401, detail="User inactive or missing")
        # Detach basics for use after session close
        db.expunge(user)
        return user
    finally:
        db.close()
