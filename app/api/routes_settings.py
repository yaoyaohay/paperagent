"""Per-user LLM / API settings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.deps import get_current_user
from app.db.models import User
from app.services import model_keys

router = APIRouter(tags=["settings"])


class LlmSettingsBody(BaseModel):
    api_key: str | None = Field(default=None, max_length=255)
    base_url: str = Field(default="", max_length=100)
    model_id: str = Field(..., min_length=1, max_length=50)
    provider: str = Field(default="openai", max_length=50)
    role: str = Field(default="compare", max_length=50)


@router.get("/settings/llm")
def get_llm_settings(user: User = Depends(get_current_user)) -> dict:
    return model_keys.public_config(user.id, "compare")


@router.put("/settings/llm")
def put_llm_settings(
    body: LlmSettingsBody, user: User = Depends(get_current_user)
) -> dict:
    try:
        return model_keys.upsert_user_config(
            user.id,
            api_key=body.api_key,
            base_url=body.base_url,
            model_id=body.model_id,
            provider=body.provider,
            role=body.role or "compare",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/llm/test")
def test_llm_settings(user: User = Depends(get_current_user)) -> dict:
    try:
        return model_keys.test_user_llm(user.id, "compare")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"连通性测试失败：{exc}"
        ) from exc
