"""Public exports for app.database."""

from .faiss_store import FaissVectorStore
from .results import RetrievalResult

__all__ = ["FaissVectorStore", "RetrievalResult"]
