"""Per-user LLM credentials only (no project .env fallback for product paths)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sqlalchemy import select, update

from app.db.models import ModelConfig
from app.db.session import get_session_factory
from app.rag.llm import LLMClient
from app.utils.config import Settings, get_settings

MISSING_API_CONFIG = (
    "尚未配置 API。请先在「API 配置」中填写 API Key、Base URL 与 Model ID。"
)


class MissingApiConfigError(ValueError):
    """Raised when the user has no usable model_configs row."""

    code = "missing_api_config"


def _mask_key(api_key: str) -> str:
    key = (api_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}…{key[-4:]}"


def user_has_llm_config(user_id: int, role: str = "compare") -> bool:
    row = get_user_model_row(user_id, role)
    return (
        row is not None
        and bool((row.api_key or "").strip())
        and bool((row.model_id or "").strip())
        and bool((row.base_url or "").strip())
    )


def get_user_model_row(user_id: int, role: str = "compare") -> ModelConfig | None:
    db = get_session_factory()()
    try:
        return db.execute(
            select(ModelConfig)
            .where(
                ModelConfig.created_by == user_id,
                ModelConfig.type == role,
                ModelConfig.is_active.is_(True),
            )
            .order_by(ModelConfig.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
    finally:
        db.close()


def public_config(user_id: int, role: str = "compare") -> dict[str, Any]:
    """Safe payload for the settings UI (never returns raw api_key)."""
    row = get_user_model_row(user_id, role)
    if row is None or not (row.api_key or "").strip():
        return {
            "role": role,
            "configured": False,
            "provider": "openai",
            "model_id": "",
            "base_url": "",
            "api_key_masked": "",
            "has_api_key": False,
            "source": "none",
        }
    return {
        "role": role,
        "configured": True,
        "provider": row.provider or "openai",
        "model_id": row.model_id or "",
        "base_url": row.base_url or "",
        "api_key_masked": _mask_key(row.api_key),
        "has_api_key": True,
        "source": "user",
    }


def upsert_user_config(
    user_id: int,
    *,
    api_key: str | None,
    base_url: str,
    model_id: str,
    provider: str = "openai",
    role: str = "compare",
) -> dict[str, Any]:
    """Create or update active config. Empty api_key keeps the previous key."""
    base_url = (base_url or "").strip()
    model_id = (model_id or "").strip()
    provider = (provider or "openai").strip() or "openai"
    key_in = (api_key or "").strip()

    if not model_id:
        raise ValueError("请填写 Model ID")
    if not base_url:
        raise ValueError("请填写 Base URL")

    db = get_session_factory()()
    try:
        row = db.execute(
            select(ModelConfig)
            .where(
                ModelConfig.created_by == user_id,
                ModelConfig.type == role,
                ModelConfig.is_active.is_(True),
            )
            .order_by(ModelConfig.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        if row is None:
            if not key_in:
                raise ValueError("请填写 API Key")
            row = ModelConfig(
                type=role,
                provider=provider,
                model_id=model_id,
                base_url=base_url,
                api_key=key_in,
                is_active=True,
                created_by=user_id,
            )
            db.add(row)
            db.flush()
        else:
            row.provider = provider
            row.model_id = model_id
            row.base_url = base_url
            if key_in:
                row.api_key = key_in
            elif not (row.api_key or "").strip():
                raise ValueError("请填写 API Key")
            row.is_active = True

        db.execute(
            update(ModelConfig)
            .where(
                ModelConfig.created_by == user_id,
                ModelConfig.type == role,
                ModelConfig.id != row.id,
            )
            .values(is_active=False)
        )
        db.commit()
        db.refresh(row)
        uid = user_id
    finally:
        db.close()

    return public_config(uid, role)


def settings_for_user(user_id: int, role: str = "compare") -> Settings:
    """Load LLM settings from the user's model_configs only (no .env fallback)."""
    base = get_settings()
    db = get_session_factory()()
    try:
        row = db.execute(
            select(ModelConfig)
            .where(
                ModelConfig.created_by == user_id,
                ModelConfig.type == role,
                ModelConfig.is_active.is_(True),
            )
            .order_by(ModelConfig.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if (
            row is None
            or not (row.api_key or "").strip()
            or not (row.model_id or "").strip()
            or not (row.base_url or "").strip()
        ):
            raise MissingApiConfigError(MISSING_API_CONFIG)
        return replace(
            base,
            openai_api_key=row.api_key.strip(),
            openai_base_url=row.base_url.strip(),
            openai_model=row.model_id.strip(),
        )
    finally:
        db.close()


def llm_for_user(user_id: int, role: str = "compare") -> LLMClient:
    return LLMClient(settings_for_user(user_id, role))


def test_user_llm(user_id: int, role: str = "compare") -> dict[str, Any]:
    """Minimal chat call to verify credentials."""
    settings = settings_for_user(user_id, role)
    client = LLMClient(settings)
    reply = client.chat(
        [{"role": "user", "content": "Reply with exactly: ok"}],
        temperature=0,
        max_tokens=8,
    )
    return {
        "ok": True,
        "model": settings.openai_model,
        "base_url": settings.openai_base_url,
        "reply": (reply or "")[:80],
    }
