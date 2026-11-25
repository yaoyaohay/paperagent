"""Lightweight BM25 for hybrid retrieval (no extra dependency).

Used alongside dense FAISS; corpora are small (per-user paper libraries).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Sequence

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", re.UNICODE)


def tokenize(text: str) -> list[str]:
    """Lowercase alnum tokens + single CJK chars (enough for HSI papers)."""
    if not text:
        return []
    return [t.lower() for t in _TOKEN_RE.findall(text)]


class BM25Index:
    """Okapi BM25 over an in-memory tokenized corpus."""

    def __init__(
        self,
        documents: Sequence[str],
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.k1 = k1
        self.b = b
        self._docs = [tokenize(d) for d in documents]
        self.n = len(self._docs)
        self.avgdl = (
            sum(len(d) for d in self._docs) / self.n if self.n else 0.0
        )
        self._df: Counter[str] = Counter()
        for doc in self._docs:
            for term in set(doc):
                self._df[term] += 1

    def score(self, query: str) -> list[float]:
        q_terms = tokenize(query)
        if not q_terms or self.n == 0:
            return [0.0] * self.n
        scores = [0.0] * self.n
        for term in q_terms:
            df = self._df.get(term, 0)
            if df == 0:
                continue
            idf = math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))
            for i, doc in enumerate(self._docs):
                if not doc:
                    continue
                tf = doc.count(term)
                if tf == 0:
                    continue
                dl = len(doc)
                denom = tf + self.k1 * (1.0 - self.b + self.b * dl / max(self.avgdl, 1e-9))
                scores[i] += idf * (tf * (self.k1 + 1.0)) / max(denom, 1e-9)
        return scores
