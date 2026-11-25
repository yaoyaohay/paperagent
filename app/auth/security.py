"""Password hashing (PBKDF2 + legacy bcrypt) + JWT access tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.utils.config import get_backend_settings


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000
    ).hex()
    return f"pbkdf2_sha256$120000${salt}${digest}"


def _verify_pbkdf2(password: str, password_hash: str) -> bool:
    try:
        algo, rounds_s, salt, digest = password_hash.split("$", 3)
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    rounds = int(rounds_s)
    check = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), rounds
    ).hex()
    return hmac.compare_digest(check, digest)


def _verify_bcrypt(password: str, password_hash: str) -> bool:
    """Accept legacy hashes from the shared users table ($2b$ / $2a$)."""
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except (ValueError, TypeError):
        return False


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash:
        return False
    if password_hash.startswith("pbkdf2_sha256$"):
        return _verify_pbkdf2(password, password_hash)
    if password_hash.startswith(("$2a$", "$2b$", "$2y$")):
        return _verify_bcrypt(password, password_hash)
    return False


def needs_rehash(password_hash: str) -> bool:
    """True when hash is legacy bcrypt — upgrade to PBKDF2 after login."""
    return bool(password_hash) and password_hash.startswith(("$2a$", "$2b$", "$2y$"))


def create_access_token(*, user_id: int, email: str) -> str:
    settings = get_backend_settings()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    payload = {"sub": str(user_id), "email": email, "exp": expire}
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_backend_settings()
    return jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
