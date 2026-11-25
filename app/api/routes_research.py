"""Research Query API — structured tools + open Evidence RAG over selected papers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.deps import get_current_user
from app.db.models import User
from app.services.library import get_library
from app.services.model_keys import MissingApiConfigError, llm_for_user, user_has_llm_config
from app.services.research_qa import run_open_qa
from app.services.research_query import run_research_query
from app.utils.config import resolve_ask_engine

router = APIRouter(tags=["research"])


class ResearchQueryBody(BaseModel):
    # min 1 enables single-paper Ask; router tools still require ≥2 internally
    paper_ids: list[str] = Field(..., min_length=1, max_length=10)
    question: str = Field(..., min_length=1, max_length=500)


@router.post("/research/query")
def research_query(
    body: ResearchQueryBody,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    library = get_library(user.id)
    try:
        papers = library.ensure_ready(list(body.paper_ids))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def rag_runner(selected: list[Any], question: str) -> dict[str, Any]:
        if not user_has_llm_config(user.id):
            raise MissingApiConfigError(
                "开放问答需要配置 API Key（Settings）。"
                "数据集/共同点类问题仍可不经 LLM 使用。"
            )
        llm = llm_for_user(user.id, "compare")
        return run_open_qa(
            selected,
            question,
            retriever=library.retriever,
            llm=llm,
            user_id=user.id,
            engine=resolve_ask_engine(),
        )

    try:
        return run_research_query(
            papers,
            body.question.strip(),
            rag_runner=rag_runner,
        )
    except MissingApiConfigError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "missing_api_config", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
