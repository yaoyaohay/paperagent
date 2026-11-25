"""PaperQA2 adapter — business layer must not import paperqa internals directly."""

from __future__ import annotations

from app.engines.paperqa2.ask import AskResult
from app.engines.paperqa2.interface import PaperQA2Engine, get_paperqa2_engine
from app.engines.paperqa2.types import EvidenceItem, IngestResult, ScopeReport

__all__ = [
    "AskResult",
    "EvidenceItem",
    "IngestResult",
    "PaperQA2Engine",
    "ScopeReport",
    "get_paperqa2_engine",
]
