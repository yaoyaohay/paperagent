"""HTTP proxy helpers for LLM / HuggingFace downloads."""

from __future__ import annotations

import os
import urllib.request


def normalize_proxy(url: str | None) -> str | None:
    """Windows often reports https://127.0.0.1:port which breaks httpx TLS-to-proxy."""
    if not url:
        return None
    u = url.strip()
    if not u:
        return None
    if u.startswith("https://127.0.0.1:") or u.startswith("https://localhost:"):
        u = "http://" + u[len("https://") :]
    return u


def resolve_http_proxy(explicit: str | None = None) -> str | None:
    """Pick proxy for outbound HTTPS.

    Priority:
    1) explicit / PAPERAGENT_HTTP_PROXY / HTTPS_PROXY / HTTP_PROXY
    2) urllib system proxies (normalized)
    """
    candidates = [
        explicit,
        os.getenv("PAPERAGENT_HTTP_PROXY"),
        os.getenv("HTTPS_PROXY"),
        os.getenv("HTTP_PROXY"),
        os.getenv("https_proxy"),
        os.getenv("http_proxy"),
    ]
    for c in candidates:
        normalized = normalize_proxy(c)
        if normalized:
            return normalized

    proxies = urllib.request.getproxies()
    for key in ("https", "http"):
        normalized = normalize_proxy(proxies.get(key))
        if normalized:
            return normalized
    return None
