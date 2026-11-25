"""Section detector — Level-1 paper sections + Level-2 subsection markers.

V1 goal: reliable Level-1 labels (Method / Experiment / …), keep raw Level-2
headings as subsection metadata — not a full nested paper tree.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.chunk.chunk_record import LEVEL1_SECTIONS

# Canonical labels used later for section-scoped retrieval
CANONICAL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Abstract": ("abstract",),
    "Introduction": ("introduction",),
    "Related Work": ("related work", "related works", "literature review"),
    "Preliminaries": ("preliminary", "preliminaries"),
    "Method": (
        "method",
        "methods",
        "methodology",
        "proposed method",
        "proposed methodology",
        "proposed network",
        "proposed approach",
        "approach",
    ),
    "Experiment": (
        "experiment",
        "experiments",
        "experimental",
        "experimental results",
        "experimental setup",
        "performance evaluation",
        "results and analysis",
        "results",
    ),
    "Discussion": ("discussion",),
    "Conclusion": (
        "conclusion",
        "conclusions",
        "conclusion and future work",
        "concluding remarks",
    ),
    "References": ("reference", "references", "bibliography"),
}

_ROMAN = r"(?:[IVX]+)"
_ARABIC = r"(?:\d{1,2})"
_LETTER = r"(?:[A-Z])"

# Major / common heading shapes (IEEE, CVPR-like, lettered subsections)
_NUMBERED_HEADING = re.compile(
    rf"^(?:"
    rf"{_ROMAN}\.\s+.+|"
    rf"{_ARABIC}[\.\)]\s+.+|"
    rf"{_ARABIC}\s+[A-Z].+|"
    rf"{_LETTER}\.\s+.+"
    rf")$",
    re.IGNORECASE,
)

_BARE_KEYWORD_HEADING = re.compile(
    r"^(?:Abstract|Introduction|Related\s+Works?|Preliminaries|"
    r"Methodology|Methods?|Experiments?|Results|Discussion|"
    r"Conclusions?|References|Acknowledgements?)\s*$",
    re.IGNORECASE,
)

# Level-2: "A. Foo", "3.1 Foo", "3.2.1 Foo", "IV-A Foo"
_LEVEL2_HEADING = re.compile(
    rf"^(?:"
    rf"{_LETTER}\.\s+\S.+|"
    rf"{_ARABIC}\.\d{{1,2}}(?:\.\d{{1,2}})?\s+\S.+|"
    rf"{_ROMAN}\s*[-–]\s*{_LETTER}\.?\s+\S.+"
    rf")$",
    re.IGNORECASE,
)

_CONTRIB_SENTENCE = re.compile(
    r"^(?:we|our|this|despite|however|furthermore|moreover|to\s+address|"
    r"in\s+this|inspired\s+by|unlike|compared\s+with)\b",
    re.I,
)


@dataclass(frozen=True)
class Subheading:
    """Level-2 heading marker inside a Level-1 section."""

    title: str
    start: int
    score: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Section:
    title: str  # raw Level-1 heading
    text: str
    start: int
    end: int
    score: int = 0
    canonical: str = ""
    level: int = 1
    subheadings: tuple[Subheading, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_title(raw: str) -> str:
    """Strip numbering prefixes: 'III. METHOD' → 'METHOD'."""
    s = raw.strip()
    s = re.sub(rf"^(?:{_ROMAN}|{_ARABIC}|{_LETTER})[\.\)]\s*", "", s, flags=re.I)
    s = re.sub(rf"^(?:{_ARABIC})\s+", "", s)
    s = re.sub(rf"^{_ARABIC}\.\d+(?:\.\d+)?\s+", "", s)
    return s.strip(" .-:")


def canonicalize_title(raw: str) -> str | None:
    """Map heading text to a Level-1 canonical name, or None if not Level-1."""
    cleaned = normalize_title(raw).lower()
    cleaned = re.sub(r"\s+", " ", cleaned)
    for canonical, keys in CANONICAL_KEYWORDS.items():
        for key in keys:
            if cleaned == key or cleaned.startswith(key + " "):
                return canonical
            # Allow "III. THE PROPOSED METHOD" style
            if key in cleaned and len(cleaned) <= len(key) + 24:
                return canonical
    return None


def is_level1_heading(raw: str) -> bool:
    title = raw.strip()
    if not title:
        return False
    if _BARE_KEYWORD_HEADING.match(title):
        return True
    canon = canonicalize_title(title)
    if canon is None or canon not in LEVEL1_SECTIONS:
        return False
    # Must look like a real heading, not a prose sentence that happens to contain "method"
    if _CONTRIB_SENTENCE.match(title):
        return False
    if _NUMBERED_HEADING.match(title) or _BARE_KEYWORD_HEADING.match(title):
        return True
    # ALL-CAPS short keyword heading without numbering
    letters = [c for c in title if c.isalpha()]
    if letters and sum(1 for c in letters if c.isupper()) / len(letters) >= 0.8:
        return True
    return False


def is_level2_heading(raw: str) -> bool:
    title = raw.strip()
    if not title or len(title) > 100:
        return False
    if is_level1_heading(title):
        return False
    if _CONTRIB_SENTENCE.match(title):
        return False
    if _LEVEL2_HEADING.match(title):
        return True
    # Short Title-Case module name without sentence starters
    words = title.split()
    if 2 <= len(words) <= 12 and not title.endswith((".", ",", ";")):
        if _NUMBERED_HEADING.match(title):
            return True
    return False


class SectionDetector:
    """Detect Level-1 sections; collect Level-2 subheadings inside them."""

    def __init__(self, text: str, min_score: int = 70) -> None:
        self.text = text or ""
        self.min_score = min_score
        self._sections: list[Section] | None = None

    def detect(self) -> list[Section]:
        if self._sections is not None:
            return self._sections

        lines = self.text.splitlines(keepends=True)
        if not lines:
            self._sections = []
            return self._sections

        offsets: list[int] = []
        pos = 0
        for line in lines:
            offsets.append(pos)
            pos += len(line)

        # Collect scored candidates, then classify L1 / L2
        raw_candidates: list[tuple[int, int, str, int]] = []
        for i, raw_line in enumerate(lines):
            title = raw_line.strip()
            if not title:
                continue
            score = self._score_line(i, lines)
            if score >= self.min_score or is_level1_heading(title) or is_level2_heading(title):
                # Boost true L1 keyword headings even if score slightly low
                if is_level1_heading(title):
                    score = max(score, self.min_score)
                raw_candidates.append((i, offsets[i], title, score))

        l1: list[tuple[int, int, str, int]] = []
        l2: list[tuple[int, str, int]] = []  # char_start, title, score
        for line_i, start, title, score in raw_candidates:
            if is_level1_heading(title) and score >= max(55, self.min_score - 15):
                l1.append((line_i, start, title, score))
            elif is_level2_heading(title) and score >= 50:
                l2.append((start, title, score))

        if not l1:
            # Fallback: whole document
            self._sections = [
                Section(
                    title="Body",
                    text=self.text.strip(),
                    start=0,
                    end=len(self.text),
                    score=0,
                    canonical="Body",
                    level=1,
                    subheadings=tuple(
                        Subheading(title=t, start=s, score=sc) for s, t, sc in l2
                    ),
                )
            ]
            return self._sections

        sections: list[Section] = []
        for idx, (line_i, start, title, score) in enumerate(l1):
            if idx + 1 < len(l1):
                end = l1[idx + 1][1]
            else:
                end = len(self.text)
            body_start = start + len(lines[line_i])
            body = self.text[body_start:end].strip()
            canon = canonicalize_title(title) or "Body"
            subs = tuple(
                Subheading(title=t, start=s, score=sc)
                for s, t, sc in l2
                if body_start <= s < end
            )
            sections.append(
                Section(
                    title=title,
                    text=body,
                    start=body_start,
                    end=end,
                    score=score,
                    canonical=canon,
                    level=1,
                    subheadings=subs,
                )
            )

        first_start = l1[0][1]
        preamble = self.text[:first_start].strip()
        if len(preamble) > 80:
            sections.insert(
                0,
                Section(
                    title="Front Matter",
                    text=preamble,
                    start=0,
                    end=first_start,
                    score=0,
                    canonical=(
                        "Abstract"
                        if "abstract" in preamble.lower()[:200]
                        else "Front Matter"
                    ),
                    level=1,
                    subheadings=tuple(
                        Subheading(title=t, start=s, score=sc)
                        for s, t, sc in l2
                        if 0 <= s < first_start
                    ),
                ),
            )

        self._sections = sections
        return self._sections

    def extract_sections(self) -> list[dict[str, Any]]:
        return [
            {
                "title": s.canonical or s.title,
                "text": s.text,
                "raw_title": s.title,
                "score": s.score,
                "subheadings": [h.to_dict() for h in s.subheadings],
            }
            for s in self.detect()
        ]

    def _score_line(self, i: int, lines: list[str]) -> int:
        title = lines[i].strip()
        if not title or len(title) > 90:
            return 0

        if re.search(r"https?://|doi\.org|@|\.(com|org|pdf)\b", title, re.I):
            return 0
        if title.count(",") >= 2 and not _NUMBERED_HEADING.match(title):
            return 0
        if _CONTRIB_SENTENCE.match(title):
            return 0

        score = 0
        prev_blank = i == 0 or not lines[i - 1].strip()
        next_line = lines[i + 1].strip() if i + 1 < len(lines) else ""

        if _NUMBERED_HEADING.match(title):
            score += 30
        if _LEVEL2_HEADING.match(title):
            score += 25
        if _BARE_KEYWORD_HEADING.match(title):
            score += 40

        if canonicalize_title(title):
            score += 25

        words = title.split()
        if len(words) <= 8 and len(title) <= 60:
            score += 20
        elif len(words) <= 12:
            score += 10

        letters = [c for c in title if c.isalpha()]
        if letters:
            upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
            if upper_ratio >= 0.75:
                score += 10

        if prev_blank:
            score += 20
        if next_line and len(next_line) > 40 and not _NUMBERED_HEADING.match(next_line):
            score += 20

        if re.match(r"^\d+\s*$", title):
            score -= 50
        if re.search(r"[=≈∈∑∏√]|\\begin", title):
            score -= 40
        if re.match(r"^\d+\s+(for|if|while|return|use|divide)\b", title, re.I):
            score -= 40
        if re.search(r"\bvol\.\s*\d+|\bpp\.\s*\d+", title, re.I):
            score -= 40
        # Long sentence-like lines
        if title.endswith(".") and len(words) > 8:
            score -= 35

        return score
