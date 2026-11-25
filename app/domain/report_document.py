"""Structured compare report document — product schema (not raw LLM prose).

UI / export / reviewer all consume this object. Markdown is a derived view.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence


_CITE_RE = re.compile(r"\[(\d+)\]")


@dataclass
class EvidenceItem:
    index: int
    paper: str
    section: str
    page: int | None
    score: float
    snippet: str
    chunk_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaperRef:
    filename: str
    short_name: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MatrixRow:
    dimension: str
    leader: str
    reason: str
    evidence_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Claim:
    text: str
    paper: str
    section: str
    evidence_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaperHighlight:
    paper: str
    advantage: str
    evidence_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaperCard:
    paper: str
    idea: str
    keywords: list[str] = field(default_factory=list)
    evidence_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompareReportDocument:
    """Canonical structured compare output for API + frontend workbench."""

    schema_version: str
    papers: list[PaperRef]
    dimensions: list[str]
    overview: dict[str, str]
    analysis: dict[str, str]
    matrix: list[MatrixRow]
    table: dict[str, dict[str, str]]
    claims: list[Claim]
    evidence: dict[str, EvidenceItem]
    highlights: list[PaperHighlight] = field(default_factory=list)
    paper_cards: list[PaperCard] = field(default_factory=list)
    cross_summary: dict[str, str] = field(default_factory=dict)
    raw_answer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "papers": [p.to_dict() for p in self.papers],
            "dimensions": list(self.dimensions),
            "overview": dict(self.overview),
            "analysis": dict(self.analysis),
            "matrix": [m.to_dict() for m in self.matrix],
            "table": self.table,
            "claims": [c.to_dict() for c in self.claims],
            "highlights": [h.to_dict() for h in self.highlights],
            "paper_cards": [c.to_dict() for c in self.paper_cards],
            "evidence": {k: v.to_dict() for k, v in self.evidence.items()},
            "cross_summary": dict(self.cross_summary),
            "raw_answer": self.raw_answer,
        }


SCHEMA_VERSION = "1.1"


def short_name(filename: str) -> str:
    stem = Path(filename).stem
    if "_" in stem:
        return stem.split("_")[0]
    parts = stem.split()
    return parts[0] if parts else stem


def extract_cite_ids(text: str) -> list[int]:
    ids: list[int] = []
    seen: set[int] = set()
    for m in _CITE_RE.finditer(text or ""):
        n = int(m.group(1))
        if n not in seen:
            seen.add(n)
            ids.append(n)
    return ids


def infer_task(texts: Sequence[str]) -> str:
    blob = " ".join(texts).lower()
    if "hyperspectral" in blob or "hsi" in blob or "高光谱" in blob:
        return "HSI Classification"
    if "remote sensing" in blob or "遥感" in blob:
        return "Remote Sensing"
    return "Paper comparison"


def build_report_document(
    *,
    papers: Sequence[str],
    dimensions: Sequence[str],
    thesis: str,
    analysis: dict[str, str],
    table: dict[str, dict[str, str]],
    detail: dict[str, dict[str, str]] | None = None,
    cross_summary: dict[str, str] | None = None,
    citations: Sequence[dict[str, Any]] | Sequence[Any] = (),
    matrix_in: Sequence[dict[str, Any]] | None = None,
    raw_answer: str = "",
) -> CompareReportDocument:
    paper_refs = [PaperRef(filename=p, short_name=short_name(p)) for p in papers]
    short_by_file = {p.filename: p.short_name for p in paper_refs}

    evidence: dict[str, EvidenceItem] = {}
    for c in citations:
        d = c.to_dict() if hasattr(c, "to_dict") else dict(c)
        idx = int(d.get("index") or 0)
        if idx <= 0:
            continue
        evidence[str(idx)] = EvidenceItem(
            index=idx,
            paper=str(d.get("source") or ""),
            section=str(d.get("section") or ""),
            page=d.get("page"),
            score=float(d.get("score") or 0.0),
            snippet=str(d.get("snippet") or ""),
            chunk_id=str(d.get("chunk_id") or ""),
        )

    thesis_clean = (thesis or "").strip() or "证据不足，无法形成核心观点。"
    matrix = _normalize_matrix(matrix_in, paper_refs)
    if not matrix:
        matrix = _synthesize_matrix(dimensions, table, cross_summary or {}, short_by_file)

    claims = _extract_claims(analysis or {}, table or {}, short_by_file)
    paper_cards = _paper_cards(paper_refs, table or {}, analysis or {})
    highlights = _highlights_from_matrix(matrix, paper_refs)
    highlights = _fill_highlights(highlights, paper_refs, paper_cards, table or {})
    overview = {
        "thesis": thesis_clean,
        "takeaway": _takeaway(thesis_clean, highlights),
        "task": infer_task(
            [thesis_clean, *(analysis or {}).values(), *(cross_summary or {}).values()]
        ),
        "trend": _trend_from(analysis, thesis_clean),
    }

    # Normalize table keys to filenames when possible
    norm_table: dict[str, dict[str, str]] = {}
    for dim in dimensions:
        row = table.get(dim) or {}
        norm_table[dim] = {p: str(row.get(p) or "") for p in papers}

    return CompareReportDocument(
        schema_version=SCHEMA_VERSION,
        papers=paper_refs,
        dimensions=list(dimensions),
        overview=overview,
        analysis=dict(analysis or {}),
        matrix=matrix,
        table=norm_table,
        claims=claims,
        highlights=highlights,
        paper_cards=paper_cards,
        evidence=evidence,
        cross_summary=dict(cross_summary or {}),
        raw_answer=raw_answer or "",
    )


def _takeaway(thesis: str, highlights: Sequence[PaperHighlight]) -> str:
    """Decision-oriented one-liner for the first screen."""
    if highlights:
        parts = [f"{h.paper}→{h.advantage}" for h in highlights[:4]]
        return "；".join(parts)
    t = thesis.strip()
    if len(t) <= 120:
        return t
    # Prefer first clause
    for sep in ("。", "；", ".", ";"):
        if sep in t:
            head = t.split(sep, 1)[0].strip()
            if len(head) >= 20:
                return head + ("。" if sep in "。；" else "")
    return t[:120].rstrip() + "…"


def _highlights_from_matrix(
    matrix: Sequence[MatrixRow],
    papers: Sequence[PaperRef],
) -> list[PaperHighlight]:
    """One advantage chip per paper from matrix leader rows."""
    best: dict[str, PaperHighlight] = {}

    def resolve(leader: str) -> str | None:
        leader = (leader or "").strip()
        if not leader or leader.startswith("（"):
            return None
        low = leader.lower()
        for p in papers:
            if p.short_name.lower() == low or p.filename.lower() == low:
                return p.short_name
        for p in papers:
            if p.short_name.lower() in low or low in p.short_name.lower():
                return p.short_name
        return None

    for row in matrix:
        name = resolve(row.leader)
        if not name or name in best:
            continue
        adv = (row.dimension or "").strip() or "关键优势"
        best[name] = PaperHighlight(
            paper=name,
            advantage=adv,
            evidence_ids=list(row.evidence_ids),
        )

    # Fill missing papers from remaining matrix reasons mentioning them
    for p in papers:
        if p.short_name in best:
            continue
        for row in matrix:
            if p.short_name.lower() in (row.reason or "").lower():
                best[p.short_name] = PaperHighlight(
                    paper=p.short_name,
                    advantage=(row.dimension or "关键特点").strip(),
                    evidence_ids=list(row.evidence_ids),
                )
                break

    return [best[p.short_name] for p in papers if p.short_name in best]


def _fill_highlights(
    highlights: Sequence[PaperHighlight],
    papers: Sequence[PaperRef],
    cards: Sequence[PaperCard],
    table: dict[str, dict[str, str]],
) -> list[PaperHighlight]:
    """Ensure every compared paper has an Overview advantage chip."""
    by_name = {h.paper: h for h in highlights}
    card_by = {c.paper: c for c in cards}
    pros = table.get("优缺点") or {}
    innov = table.get("创新点") or {}
    out: list[PaperHighlight] = []
    for p in papers:
        if p.short_name in by_name:
            out.append(by_name[p.short_name])
            continue
        card = card_by.get(p.short_name)
        if card and card.keywords:
            out.append(
                PaperHighlight(
                    paper=p.short_name,
                    advantage=card.keywords[0],
                    evidence_ids=list(card.evidence_ids),
                )
            )
            continue
        cell = (pros.get(p.filename) or innov.get(p.filename) or "").strip()
        adv = "见对照表"
        if cell and cell != "Not found in evidence":
            # first short clause as advantage hint
            adv = cell.split("。")[0].split("；")[0]
            if len(adv) > 28:
                adv = adv[:28].rstrip() + "…"
        out.append(
            PaperHighlight(
                paper=p.short_name,
                advantage=adv,
                evidence_ids=extract_cite_ids(cell),
            )
        )
    return out


def _paper_cards(
    papers: Sequence[PaperRef],
    table: dict[str, dict[str, str]],
    analysis: dict[str, str],
) -> list[PaperCard]:
    innov = table.get("创新点") or {}
    backbone = table.get("Backbone") or {}
    method_blob = analysis.get("核心方法差异") or ""
    cards: list[PaperCard] = []
    for p in papers:
        text = (innov.get(p.filename) or backbone.get(p.filename) or "").strip()
        if not text or text == "Not found in evidence":
            # fallback: sentence mentioning the paper in method analysis
            for sentence in _split_sentences(method_blob):
                if p.short_name in sentence:
                    text = sentence
                    break
        idea = text if len(text) <= 140 else text[:140].rstrip() + "…"
        keywords = _keywords_from(text)
        cards.append(
            PaperCard(
                paper=p.short_name,
                idea=idea or "证据不足，无法概括。",
                keywords=keywords,
                evidence_ids=extract_cite_ids(text),
            )
        )
    return cards


def _keywords_from(text: str) -> list[str]:
    if not text:
        return []
    # Pull CamelCase / ALLCAPS-ish module tokens
    tokens = re.findall(r"\b[A-Z][A-Za-z0-9]{2,}(?:-[A-Za-z0-9]+)?\b", text)
    seen: set[str] = set()
    out: list[str] = []
    for t in tokens:
        if t.lower() in {"the", "and", "for", "with"}:
            continue
        if t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= 4:
            break
    return out


def _trend_from(analysis: dict[str, str], thesis: str) -> str:
    for key in ("研究启发", "核心方法差异"):
        text = (analysis.get(key) or "").strip()
        if text:
            # Keep a scannable blurb
            return text if len(text) <= 220 else text[:220].rstrip() + "…"
    t = (thesis or "").strip()
    return t if len(t) <= 220 else t[:220].rstrip() + "…"


def _normalize_matrix(
    matrix_in: Sequence[dict[str, Any]] | None,
    papers: Sequence[PaperRef],
) -> list[MatrixRow]:
    if not matrix_in:
        return []
    shorts = {p.short_name.lower(): p.short_name for p in papers}
    files = {p.filename.lower(): p.short_name for p in papers}
    out: list[MatrixRow] = []
    for row in matrix_in:
        if not isinstance(row, dict):
            continue
        dim = str(row.get("dimension") or row.get("维度") or "").strip()
        leader_raw = str(row.get("leader") or row.get("领先方法") or "").strip()
        reason = str(row.get("reason") or row.get("原因") or "").strip()
        if not dim or not leader_raw:
            continue
        leader = (
            shorts.get(leader_raw.lower())
            or files.get(leader_raw.lower())
            or next(
                (
                    p.short_name
                    for p in papers
                    if leader_raw.lower() in p.short_name.lower()
                    or p.short_name.lower() in leader_raw.lower()
                ),
                leader_raw,
            )
        )
        eids = row.get("evidence_ids") or extract_cite_ids(
            f"{reason} {row.get('evidence') or ''}"
        )
        out.append(
            MatrixRow(
                dimension=dim,
                leader=leader,
                reason=reason or "见对照表",
                evidence_ids=[int(x) for x in eids],
            )
        )
    return out


def _synthesize_matrix(
    dimensions: Sequence[str],
    table: dict[str, dict[str, str]],
    cross: dict[str, str],
    short_by_file: dict[str, str],
) -> list[MatrixRow]:
    """Fallback when LLM did not return matrix: one highlight row per dimension."""
    rows: list[MatrixRow] = []
    for dim in dimensions:
        cells = table.get(dim) or {}
        leader_file, reason = _pick_highlight(cells)
        if not leader_file:
            cross_text = (cross.get(dim) or "").strip()
            if not cross_text:
                continue
            rows.append(
                MatrixRow(
                    dimension=dim,
                    leader="（横向）",
                    reason=cross_text if len(cross_text) <= 160 else cross_text[:160] + "…",
                    evidence_ids=extract_cite_ids(cross_text),
                )
            )
            continue
        rows.append(
            MatrixRow(
                dimension=dim,
                leader=short_by_file.get(leader_file, short_name(leader_file)),
                reason=reason,
                evidence_ids=extract_cite_ids(reason),
            )
        )
    return rows


def _pick_highlight(cells: dict[str, str]) -> tuple[str, str]:
    """Prefer the cell with densest digits / concrete claims as a weak 'leader'."""
    best_file = ""
    best_score = -1
    best_text = ""
    for paper, text in cells.items():
        t = (text or "").strip()
        if not t or t == "Not found in evidence":
            continue
        score = len(re.findall(r"\d+(?:\.\d+)?%?", t)) * 2 + len(t) // 80
        if "优势" in t or "SOTA" in t.upper() or "提升" in t:
            score += 3
        if score > best_score:
            best_score = score
            best_file = paper
            best_text = t if len(t) <= 160 else t[:160].rstrip() + "…"
    return best_file, best_text


def _extract_claims(
    analysis: dict[str, str],
    table: dict[str, dict[str, str]],
    short_by_file: dict[str, str],
) -> list[Claim]:
    claims: list[Claim] = []
    for section, body in analysis.items():
        for sentence in _split_sentences(body or ""):
            eids = extract_cite_ids(sentence)
            if not eids:
                continue
            paper = _guess_paper(sentence, short_by_file)
            claims.append(
                Claim(
                    text=sentence.strip(),
                    paper=paper,
                    section=section,
                    evidence_ids=eids,
                )
            )
            if len(claims) >= 24:
                return claims

    for dim, row in table.items():
        for paper, text in row.items():
            eids = extract_cite_ids(text or "")
            if not eids:
                continue
            snippet = (text or "").strip()
            if len(snippet) > 180:
                snippet = snippet[:180].rstrip() + "…"
            claims.append(
                Claim(
                    text=snippet,
                    paper=short_by_file.get(paper, short_name(paper)),
                    section=dim,
                    evidence_ids=eids,
                )
            )
            if len(claims) >= 36:
                return claims
    return claims


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？；\n])", text)
    return [p.strip() for p in parts if p and p.strip()]


def _guess_paper(sentence: str, short_by_file: dict[str, str]) -> str:
    hits = []
    for filename, short in short_by_file.items():
        if short and short in sentence:
            hits.append(short)
        elif Path(filename).stem in sentence:
            hits.append(short)
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        return "多篇"
    return ""
