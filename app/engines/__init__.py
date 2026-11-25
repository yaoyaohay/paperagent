"""Engine adapters (PaperQA2, future backends). Business code imports from here."""

from __future__ import annotations

from app.engines.paperqa2.interface import PaperQA2Engine, get_paperqa2_engine

__all__ = ["PaperQA2Engine", "get_paperqa2_engine"]
