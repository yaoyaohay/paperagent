"""Build per-user paperqa.Settings without mutating process-global env vars."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from paperqa import Settings
from paperqa.settings import MultimodalOptions, make_default_litellm_model_list_settings

from app.engines.paperqa2.constants import DEFAULT_EMBEDDING, PINNED_PAPER_QA_VERSION
from app.utils.config import get_paperqa2_settings


@dataclass(frozen=True)
class UserLLMConfig:
    """Mirror of a ``model_configs`` row (no ORM dependency here)."""

    user_id: int
    api_key: str
    base_url: str
    model_id: str
    provider: str = "openai"


def _litellm_model_name(model_id: str, base_url: str) -> str:
    mid = (model_id or "").strip()
    base = (base_url or "").lower()
    if "deepseek" in base or mid.startswith("deepseek"):
        if mid.startswith(("openai/", "deepseek/")):
            return mid
        return f"openai/{mid}"
    if mid.startswith(("openai/", "deepseek/", "anthropic/")):
        return mid
    return f"openai/{mid}"


def make_llm_config(cfg: UserLLMConfig, *, temperature: float = 0.0) -> dict[str, Any]:
    litellm_model = _litellm_model_name(cfg.model_id, cfg.base_url)
    base = make_default_litellm_model_list_settings(litellm_model, temperature)
    entry = base["model_list"][0]
    entry["model_name"] = litellm_model
    entry["litellm_params"] = {
        **entry.get("litellm_params", {}),
        "model": litellm_model,
        "api_key": cfg.api_key,
        "api_base": cfg.base_url.rstrip("/"),
        "temperature": temperature,
    }
    base["name"] = litellm_model
    return base


def make_user_settings(
    cfg: UserLLMConfig,
    *,
    embedding: str | None = None,
    use_doc_details: bool = False,
    multimodal: MultimodalOptions | bool = MultimodalOptions.ON_WITHOUT_ENRICHMENT,
    evidence_skip_summary: bool = True,
    temperature: float = 0.0,
    chunk_chars: int | None = None,
    overlap: int | None = None,
) -> Settings:
    """Isolated Settings for one user; credentials live only in llm_config."""
    pqa = get_paperqa2_settings()
    emb = embedding or pqa.embedding or DEFAULT_EMBEDDING
    llm_config = make_llm_config(cfg, temperature=temperature)
    cc = chunk_chars if chunk_chars is not None else pqa.chunk_chars
    ov = overlap if overlap is not None else pqa.overlap
    return Settings(
        llm=llm_config["name"],
        summary_llm=llm_config["name"],
        llm_config=llm_config,
        summary_llm_config=llm_config,
        embedding=emb,
        temperature=temperature,
        parsing={
            "use_doc_details": use_doc_details,
            "multimodal": multimodal,
            "reader_config": {"chunk_chars": cc, "overlap": ov},
        },
        answer={"evidence_skip_summary": evidence_skip_summary},
        agent={
            "agent_llm": llm_config["name"],
            "agent_llm_config": llm_config,
        },
    )


def extract_router_api_keys(settings: Settings) -> list[str]:
    cfg = settings.llm_config or {}
    keys: list[str] = []
    for item in cfg.get("model_list") or []:
        params = item.get("litellm_params") or {}
        if "api_key" in params:
            keys.append(str(params["api_key"]))
    return keys


def paperqa_settings_for_user(
    user_id: int,
    *,
    role: str = "compare",
    evidence_skip_summary: bool = True,
) -> Settings:
    """Load credentials from Postgres ``model_configs`` → paperqa Settings."""
    from app.services.model_keys import MissingApiConfigError, get_user_model_row

    row = get_user_model_row(user_id, role)
    if (
        row is None
        or not (row.api_key or "").strip()
        or not (row.model_id or "").strip()
        or not (row.base_url or "").strip()
    ):
        raise MissingApiConfigError(
            "尚未配置 API。请先在「API 配置」中填写后再使用 PaperQA2 引擎。"
        )
    cfg = UserLLMConfig(
        user_id=int(user_id),
        api_key=row.api_key.strip(),
        base_url=row.base_url.strip(),
        model_id=row.model_id.strip(),
        provider=(row.provider or "openai").strip() or "openai",
    )
    return make_user_settings(cfg, evidence_skip_summary=evidence_skip_summary)


def assert_pinned_version() -> str:
    from importlib.metadata import version

    installed = version("paper-qa")
    if installed != PINNED_PAPER_QA_VERSION:
        raise RuntimeError(
            f"paper-qa version mismatch: installed={installed}, "
            f"pinned={PINNED_PAPER_QA_VERSION}"
        )
    return installed
