"""OpenAI-compatible LLM client (DeepSeek / Agnes / OpenAI / gateways)."""

from __future__ import annotations

import os
from typing import Any

import httpx
from openai import OpenAI

from app.utils.config import Settings, get_settings
from app.utils.proxy import resolve_http_proxy


def _http_client(proxy: str | None = None, *, timeout_s: float = 180.0) -> httpx.Client:
    """Build httpx client.

    Default trust_env=False to avoid broken https://127.0.0.1 proxy URLs.
    Pass an explicit http:// proxy instead (Clash/V2Ray local port).
    """
    trust_env = os.getenv("PAPERAGENT_HTTP_TRUST_ENV", "0").strip() == "1"
    resolved = resolve_http_proxy(proxy)
    kwargs: dict = {
        "trust_env": trust_env,
        "timeout": httpx.Timeout(timeout_s, connect=30.0),
    }
    if resolved:
        kwargs["proxy"] = resolved
    return httpx.Client(**kwargs)


def _message_text(message: Any) -> str:
    """Prefer final content; fall back to reasoning_content (DeepSeek thinking)."""
    content = getattr(message, "content", None)
    if isinstance(content, str) and content.strip():
        return content.strip()
    reasoning = getattr(message, "reasoning_content", None)
    if isinstance(reasoning, str) and reasoning.strip():
        return reasoning.strip()
    # Some SDK versions stash extras in model_extra / dict
    if hasattr(message, "model_extra") and isinstance(message.model_extra, dict):
        extra = message.model_extra.get("reasoning_content")
        if isinstance(extra, str) and extra.strip():
            return extra.strip()
    return ""


class LLMClient:
    """Thin wrapper around chat.completions for RAG / compare."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.has_openai_key:
            raise RuntimeError(
                "OPENAI_API_KEY is empty. Configure API in the settings page."
            )
        self._proxy = resolve_http_proxy(self.settings.http_proxy or None)
        self._client = OpenAI(
            api_key=self.settings.openai_api_key,
            base_url=self.settings.openai_base_url,
            http_client=_http_client(self._proxy),
        )

    @property
    def model(self) -> str:
        return self.settings.openai_model

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        disable_thinking: bool = True,
    ) -> str:
        """Chat completion.

        ``disable_thinking=True`` (default) opts out of DeepSeek-V4 thinking mode so
        structured JSON calls do not burn the whole token budget on reasoning and
        return an empty ``content`` field.
        """
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if disable_thinking:
            kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

        try:
            response = self._client.chat.completions.create(**kwargs)
        except Exception:
            # Older gateways may reject unknown extra_body — retry plain.
            if "extra_body" in kwargs:
                kwargs.pop("extra_body", None)
                response = self._client.chat.completions.create(**kwargs)
            else:
                raise

        text = _message_text(response.choices[0].message)
        if not text:
            finish = getattr(response.choices[0], "finish_reason", None)
            raise RuntimeError(
                f"LLM returned empty content (model={self.model}, finish={finish}). "
                "Check API config, or try disable_thinking / higher max_tokens."
            )
        return text
