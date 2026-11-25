"""Multi-paper comparison — analyst report mode (narrative first, table appendix)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from app.chunk.chunk_record import ChunkRecord
from app.database.results import RetrievalResult
from app.rag.llm import LLMClient
from app.rag.prompts import ANALYSIS_SECTIONS, COMPARE_ANALYST_SYSTEM
from app.rag.qa import Citation, SupportsChat, hits_to_citations, index_pdf
from app.rag.retriever import Retriever

# Fixed V1 dimensions (product MVP)
DEFAULT_DIMENSIONS: list[dict[str, Any]] = [
    {
        "key": "innovation",
        "title": "研究贡献（Innovation）",
        "query": (
            "What problem does this paper address and what are the main innovations, "
            "contributions, and proposed modules compared with prior work?"
        ),
        "sections": ["Introduction", "Method", "Abstract", "Front Matter"],
    },
    {
        "key": "backbone",
        "title": "方法结构（Backbone）",
        "query": (
            "What is the overall network architecture, backbone, scanning mechanism, "
            "and key modules?"
        ),
        "sections": ["Method", "Introduction"],
    },
    {
        "key": "dataset",
        "title": "数据与任务（Dataset）",
        "query": (
            "Which datasets are used, how many classes/bands/samples, and what "
            "train-test split protocol is used?"
        ),
        "sections": ["Experiment"],
    },
    {
        "key": "results",
        "title": "实验表现（Results）",
        "query": (
            "What OA, AA, Kappa and notable per-class or ablation results are reported "
            "against baselines?"
        ),
        "sections": ["Experiment"],
    },
    {
        "key": "pros_cons",
        "title": "局限分析（Limitations）",
        "query": (
            "What advantages, efficiency claims, limitations, failure cases, or future "
            "work are discussed?"
        ),
        "sections": ["Conclusion", "Discussion", "Experiment", "Introduction"],
    },
]


@dataclass
class CompareReport:
    papers: list[str]
    dimensions: list[str]
    thesis: str
    analysis: dict[str, str]
    table: dict[str, dict[str, str]]
    detail: dict[str, dict[str, str]]
    cross_summary: dict[str, str]
    citations: list[Citation]
    raw_answer: str = ""
    matrix: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "papers": self.papers,
            "dimensions": self.dimensions,
            "thesis": self.thesis,
            "analysis": self.analysis,
            "table": self.table,
            "detail": self.detail,
            "cross_summary": self.cross_summary,
            "matrix": list(self.matrix or []),
            "citations": [c.to_dict() for c in self.citations],
            "raw_answer": self.raw_answer,
        }

    def to_markdown(self) -> str:
        """Narrative first, structured table as appendix."""
        if not self.papers or not self.dimensions:
            return "_Empty comparison report_"

        short_names = [_short_name(p) for p in self.papers]
        lines: list[str] = [
            "# 多论文对比分析报告",
            "",
            f"**对比论文：** {' · '.join(short_names)}",
            "",
            "## 核心观点",
            "",
            self.thesis or "证据不足，无法形成核心观点。",
            "",
            "## 深度分析",
            "",
        ]

        for section in ANALYSIS_SECTIONS:
            body = (self.analysis.get(section) or "").strip()
            lines.append(f"### {section}")
            lines.append("")
            lines.append(body or "证据不足，无法判断。")
            lines.append("")

        # Appendix: scan table
        header = "| 对比项 | " + " | ".join(short_names) + " |"
        sep = "| --- | " + " | ".join(["---"] * len(self.papers)) + " |"
        rows = [header, sep]
        for dim in self.dimensions:
            cells = []
            for paper in self.papers:
                cell = (self.table.get(dim) or {}).get(paper, "")
                cells.append(_md_cell(cell) if cell else "")
            rows.append("| " + dim + " | " + " | ".join(cells) + " |")

        lines.extend(
            [
                "## 详细数据附录",
                "",
                "### 扫读对照表",
                "",
                *rows,
                "",
            ]
        )

        # Optional per-dimension notes
        has_detail = any(
            (self.detail.get(dim) or {}).get(p)
            and (self.detail.get(dim) or {}).get(p) != "Not found in evidence"
            for dim in self.dimensions
            for p in self.papers
        )
        if has_detail:
            lines.append("### 分维备注")
            lines.append("")
            for dim in self.dimensions:
                lines.append(f"#### {dim}")
                lines.append("")
                for paper in self.papers:
                    note = (self.detail.get(dim) or {}).get(paper, "")
                    summary = (self.table.get(dim) or {}).get(paper, "")
                    body = note or summary
                    if not body or body == "Not found in evidence":
                        continue
                    lines.append(f"- **{_short_name(paper)}：** {body}")
                cross = (self.cross_summary.get(dim) or "").strip()
                if cross:
                    lines.append(f"- **横向：** {cross}")
                lines.append("")

        return "\n".join(lines).strip() + "\n"


class PaperComparer:
    """Index multiple papers and generate an analyst-style comparison report."""

    def __init__(
        self,
        retriever: Retriever | None = None,
        llm: SupportsChat | None = None,
        max_papers: int = 5,
        expand_neighbors: int = 1,
        *,
        user_id: int | None = None,
        evidence_engine: str | None = None,
    ) -> None:
        self.retriever = retriever or Retriever()
        self._llm = llm
        self.max_papers = max_papers
        self.expand_neighbors = expand_neighbors
        self._indexed: list[str] = []
        self.user_id = user_id
        self.evidence_engine = evidence_engine  # None → resolve at gather time
        self.last_evidence_stats: dict[str, Any] | None = None

    @property
    def llm(self) -> SupportsChat:
        if self._llm is None:
            self._llm = LLMClient()
        return self._llm

    @property
    def indexed_sources(self) -> list[str]:
        return list(self._indexed)

    def index_pdf(self, path: str, *, paper_id: str) -> list[ChunkRecord]:
        records = index_pdf(path, self.retriever, paper_id=paper_id)
        source = Path(path).name
        if source not in self._indexed:
            self._indexed.append(source)
        return records

    def index_pdfs(
        self, paths: Sequence[str], *, paper_ids: Sequence[str]
    ) -> list[str]:
        if len(paths) < 2:
            raise ValueError("Compare requires at least 2 papers")
        if len(paths) > self.max_papers:
            raise ValueError(f"Compare supports at most {self.max_papers} papers")
        if len(paper_ids) != len(paths):
            raise ValueError("paper_ids must align 1:1 with paths")
        sources: list[str] = []
        for path, pid in zip(paths, paper_ids):
            self.index_pdf(path, paper_id=pid)
            sources.append(Path(path).name)
        return sources

    def gather_evidence_legacy(
        self,
        papers: Sequence[str],
        dimensions: Sequence[dict[str, Any]],
        *,
        paper_ids: Sequence[str] | None = None,
        top_k_per_paper: int = 4,
    ) -> list[RetrievalResult]:
        """Legacy FAISS+BM25 retrieve per (paper, dimension). Kept for rollback."""
        ids = list(paper_ids) if paper_ids is not None else [None] * len(papers)
        if len(ids) != len(papers):
            raise ValueError("paper_ids must align 1:1 with papers")

        seen: set[str] = set()
        hits: list[RetrievalResult] = []
        for dim in dimensions:
            query = str(dim["query"])
            sections = dim.get("sections")
            for paper, pid in zip(papers, ids):
                filter_kw: dict[str, Any] = (
                    {"paper_ids": [pid]} if pid else {"sources": [paper]}
                )
                found = self.retriever.retrieve(
                    query,
                    top_k=top_k_per_paper,
                    sections=sections,
                    expand_neighbors=self.expand_neighbors,
                    **filter_kw,
                )
                if len(found) < max(1, top_k_per_paper // 2):
                    extra = self.retriever.retrieve(
                        query,
                        top_k=top_k_per_paper,
                        expand_neighbors=self.expand_neighbors,
                        **filter_kw,
                    )
                    found = _merge_hits(found, extra)
                for hit in found:
                    if hit.record.id in seen:
                        continue
                    seen.add(hit.record.id)
                    hits.append(hit)
        return hits

    def gather_evidence(
        self,
        papers: Sequence[str],
        dimensions: Sequence[dict[str, Any]],
        *,
        paper_ids: Sequence[str] | None = None,
        top_k_per_paper: int = 4,
        evidence_engine: str | None = None,
        user_id: int | None = None,
    ) -> list[RetrievalResult]:
        """Pluggable evidence gather (legacy | paperqa2 | dual).

        Prefer paper_ids for scoping; ``papers`` remain display keys.
        When paper_ids is provided it must align 1:1 with papers.
        """
        from app.rag.evidence_provider import build_compare_evidence_provider
        from app.utils.config import resolve_compare_engine

        if paper_ids is not None and len(list(paper_ids)) != len(papers):
            raise ValueError("paper_ids must align 1:1 with papers")

        mode = resolve_compare_engine(
            evidence_engine if evidence_engine is not None else self.evidence_engine
        )
        uid = user_id if user_id is not None else self.user_id

        if mode == "legacy":
            # Legacy accepts None paper_ids (falls back to source filter).
            hits = self.gather_evidence_legacy(
                papers,
                dimensions,
                paper_ids=paper_ids,
                top_k_per_paper=top_k_per_paper,
            )
            self.last_evidence_stats = {
                "engine": "legacy",
                "total_hits": len(hits),
                "n_calls": 1,
                "calls": [
                    {
                        "mode": "legacy_batch",
                        "hits": len(hits),
                        "n_papers": len(papers),
                        "n_dims": len(dimensions),
                    }
                ],
                "errors": [],
            }
            print(
                f"[PaperAgent][Compare][legacy] hits={len(hits)} "
                f"papers={len(papers)} dims={len(dimensions)}",
                flush=True,
            )
            return hits

        ids = [str(x) for x in (paper_ids or [])]
        if not ids:
            raise ValueError("paper_ids are required for PaperQA2 Compare evidence")
        provider = build_compare_evidence_provider(
            engine=mode, comparer=self, user_id=uid
        )
        hits = provider.gather(
            papers,
            dimensions,
            paper_ids=ids,
            top_k_per_paper=top_k_per_paper,
        )
        stats = getattr(provider, "stats", None)
        self.last_evidence_stats = stats.to_dict() if stats is not None else None
        return hits

    def compare(
        self,
        papers: Sequence[str] | None = None,
        dimensions: Sequence[dict[str, Any]] | None = None,
        *,
        paper_ids: Sequence[str] | None = None,
        top_k_per_paper: int = 4,
        temperature: float = 0.2,
        paper_facts: dict[str, dict[str, Any]] | None = None,
        evidence_engine: str | None = None,
        user_id: int | None = None,
    ) -> CompareReport:
        selected = list(papers or self._indexed)
        if len(selected) < 2:
            raise ValueError("Need at least 2 indexed papers to compare")
        if len(selected) > self.max_papers:
            raise ValueError(f"At most {self.max_papers} papers allowed")
        if paper_ids is not None and len(paper_ids) != len(selected):
            raise ValueError("paper_ids must align 1:1 with papers")

        dims = list(dimensions or DEFAULT_DIMENSIONS)
        dim_titles = [str(d["title"]) for d in dims]
        facts = paper_facts or {}

        hits = self.gather_evidence(
            selected,
            dims,
            paper_ids=paper_ids,
            top_k_per_paper=top_k_per_paper,
            evidence_engine=evidence_engine,
            user_id=user_id,
        )
        if not hits:
            empty = {t: {p: "Not found in evidence" for p in selected} for t in dim_titles}
            return CompareReport(
                papers=selected,
                dimensions=dim_titles,
                thesis="证据不足，无法形成核心观点。",
                analysis={s: "证据不足，无法判断。" for s in ANALYSIS_SECTIONS},
                table=empty,
                detail=empty,
                cross_summary={t: "No evidence retrieved." for t in dim_titles},
                citations=[],
                raw_answer="",
                matrix=[],
            )

        messages = build_compare_messages(
            selected, dim_titles, hits, paper_facts=facts
        )
        # 3-paper analyst reports are long; keep headroom so JSON is not cut mid-object.
        raw = self.llm.chat(messages, temperature=temperature, max_tokens=8192)
        parsed = parse_compare_json(raw, selected, dim_titles)

        report = CompareReport(
            papers=selected,
            dimensions=dim_titles,
            thesis=parsed["thesis"],
            analysis=parsed["analysis"],
            table=parsed["table"],
            detail=parsed["detail"],
            cross_summary=parsed["cross_summary"],
            matrix=parsed.get("matrix") or [],
            citations=hits_to_citations(hits),
            raw_answer=raw,
        )
        if facts:
            from app.services.paper_facts import apply_facts_to_report

            report = apply_facts_to_report(report, facts)
        return report


def build_compare_messages(
    papers: Sequence[str],
    dim_titles: Sequence[str],
    hits: Sequence[RetrievalResult],
    paper_facts: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    evidence = format_evidence_detailed(hits, max_chars=2000)
    alias_lines = [
        f"- filename=`{p}` | short=`{_short_name(p)}` | stem=`{Path(p).stem}`"
        for p in papers
    ]
    from app.services.paper_facts import format_facts_block

    facts_block = format_facts_block(paper_facts or {}, short_name_fn=_short_name)
    facts_section = f"\n{facts_block}\n\n" if facts_block else "\n"
    user = (
        "请基于下列证据完成多论文对比分析。\n\n"
        "Papers to compare (filename preferred; short/stem accepted as keys):\n"
        + "\n".join(alias_lines)
        + "\n\n"
        "Appendix table dimensions (exact titles as keys):\n- "
        + "\n- ".join(dim_titles)
        + "\n\n"
        "Analysis sections required in JSON `analysis`:\n- "
        + "\n- ".join(ANALYSIS_SECTIONS)
        + facts_section
        + f"Evidence passages (some chunks already expanded with neighboring context):\n{evidence}\n\n"
        "思考步骤（写入对应 analysis 字段，不要省略）：\n"
        "1) 先分别概括每篇要解决的核心问题；\n"
        "2) 再比较解决思路的根本不同（结构/扫描/输入处理/效率等）；\n"
        "3) 再解读实验数字与可比性（主结果与消融必须分开写）；\n"
        "4) 最后给出优势局限与对读者的启发。\n"
        "若某点证据不足，必须写“证据不足，无法判断”，禁止脑补。\n"
        "IMPORTANT: output valid JSON only. No markdown fences.\n"
        "IMPORTANT: numeric OA in analysis must match Fact Bank main results unless "
        "explicitly labeled as ablation.\n"
    )
    return [
        {"role": "system", "content": COMPARE_ANALYST_SYSTEM},
        {"role": "user", "content": user},
    ]


def format_evidence_detailed(
    hits: Sequence[RetrievalResult],
    *,
    max_chars: int = 2000,
) -> str:
    blocks: list[str] = []
    for i, hit in enumerate(hits, start=1):
        meta = hit.record.metadata
        page = meta.page_start if meta.page_start is not None else "?"
        sec = meta.section_id + (f"/{meta.subsection}" if meta.subsection else "")
        header = (
            f"[{i}] source={meta.source} | section={sec} | "
            f"page={page} | score={hit.score:.3f}"
        )
        text = hit.record.content.strip()
        if len(text) > max_chars:
            text = text[:max_chars] + "..."
        blocks.append(f"{header}\n{text}")
    return "\n\n".join(blocks)


def parse_compare_json(
    raw: str,
    papers: Sequence[str],
    dim_titles: Sequence[str],
) -> dict[str, Any]:
    """Parse analyst JSON; tolerate short paper names / slightly different keys."""
    payload = _extract_json_object(raw)
    empty_table = {t: {p: "Not found in evidence" for p in papers} for t in dim_titles}
    if not isinstance(payload, dict):
        note = (
            "Model output was not valid JSON, so the report could not be filled. "
            "See raw_answer / compare-latest.raw.txt for the original response."
        )
        return {
            "thesis": note,
            "analysis": {s: note for s in ANALYSIS_SECTIONS},
            "table": empty_table,
            "detail": empty_table,
            "cross_summary": {t: note for t in dim_titles},
            "matrix": [],
        }

    thesis = str(
        payload.get("thesis")
        or payload.get("核心观点")
        or payload.get("summary")
        or ""
    ).strip()

    analysis_in = _as_dict(payload.get("analysis") or payload.get("深度分析"))
    analysis: dict[str, str] = {}
    for section in ANALYSIS_SECTIONS:
        val = _dict_get(analysis_in, [section, section.replace("差异", ""), section.lower()])
        analysis[section] = str(val or "").strip() or "证据不足，无法判断。"

    table_in = _as_dict(payload.get("table") or payload.get("对比表"))
    detail_in = _as_dict(payload.get("detail") or payload.get("详细"))
    cross_in = _as_dict(payload.get("cross_summary") or payload.get("横向结论"))

    table: dict[str, dict[str, str]] = {}
    detail: dict[str, dict[str, str]] = {}
    cross: dict[str, str] = {}
    for dim in dim_titles:
        table[dim] = _row_from(table_in, dim, papers)
        detail_row = _row_from(detail_in, dim, papers, allow_empty=True)
        detail[dim] = {
            p: (detail_row.get(p) or table[dim].get(p) or "Not found in evidence")
            for p in papers
        }
        cross_val = _dict_get(cross_in, _dimension_aliases(dim))
        cross[dim] = str(cross_val or "")

    if not thesis:
        # Fallback: stitch first analysis paragraphs
        thesis = "；".join(
            analysis[s][:80] for s in ANALYSIS_SECTIONS[:2] if analysis.get(s)
        ) or "证据不足，无法形成核心观点。"

    matrix = _parse_matrix(payload.get("matrix") or payload.get("领先矩阵"))

    return {
        "thesis": thesis,
        "analysis": analysis,
        "table": table,
        "detail": detail,
        "cross_summary": cross,
        "matrix": matrix,
    }


def _parse_matrix(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        dim = str(item.get("dimension") or item.get("维度") or "").strip()
        leader = str(item.get("leader") or item.get("领先方法") or "").strip()
        reason = str(item.get("reason") or item.get("原因") or "").strip()
        if not dim or not leader:
            continue
        eids = item.get("evidence_ids")
        if not isinstance(eids, list):
            eids = [int(x) for x in re.findall(r"\[(\d+)\]", reason)]
        out.append(
            {
                "dimension": dim,
                "leader": leader,
                "reason": reason,
                "evidence_ids": eids,
            }
        )
    return out


def _row_from(
    mapping: Any,
    dim: str,
    papers: Sequence[str],
    *,
    allow_empty: bool = False,
) -> dict[str, str]:
    row_in = _dict_get(mapping, _dimension_aliases(dim))
    if not isinstance(row_in, dict):
        row_in = {}
    row: dict[str, str] = {}
    for paper in papers:
        value = _dict_get(row_in, _paper_aliases(paper))
        text = str(value).strip() if value is not None else ""
        if text:
            row[paper] = text
        elif allow_empty:
            row[paper] = ""
        else:
            row[paper] = "Not found in evidence"
    return row


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _paper_aliases(paper: str) -> list[str]:
    stem = Path(paper).stem
    short = _short_name(paper)
    aliases = [
        paper,
        stem,
        short,
        paper.lower(),
        stem.lower(),
        short.lower(),
        stem.replace("_", " "),
        short.replace("_", " "),
    ]
    seen: set[str] = set()
    out: list[str] = []
    for a in aliases:
        if a and a not in seen:
            seen.add(a)
            out.append(a)
    return out


def _dimension_aliases(dim: str) -> list[str]:
    mapping = {
        "创新点": ["创新点", "innovation", "Innovation", "contribution", "Contribution"],
        "Backbone": ["Backbone", "backbone", "网络结构", "Architecture", "architecture"],
        "数据集": ["数据集", "dataset", "Dataset", "datasets", "Datasets"],
        "实验结果": ["实验结果", "results", "Results", "experimental results"],
        "优缺点": ["优缺点", "pros_cons", "pros/cons", "advantages", "limitations"],
    }
    return mapping.get(dim, [dim])


def _dict_get(mapping: Any, aliases: Sequence[str]) -> Any:
    if not isinstance(mapping, dict) or not mapping:
        return None
    lower_map = {str(k).strip().lower(): v for k, v in mapping.items()}
    for alias in aliases:
        if alias in mapping:
            return mapping[alias]
        hit = lower_map.get(alias.lower())
        if hit is not None:
            return hit
    for alias in aliases:
        a = alias.lower()
        for key, value in mapping.items():
            k = str(key).strip().lower()
            if not k:
                continue
            if a == k or a in k or k in a or k.startswith(a) or a.startswith(k):
                return value
    return None


def _extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = _strip_code_fence(text.strip())
    candidates = [cleaned, _escape_inner_quotes(cleaned)]
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    blob = match.group(0) if match else None
    if blob and blob not in candidates:
        candidates.extend([blob, _escape_inner_quotes(blob)])

    for candidate in candidates:
        data = _try_load_json_dict(candidate)
        if data is not None:
            return data
        # Model often hits max_tokens mid-object; salvage completed keys.
        repaired = _repair_truncated_json(candidate)
        if repaired and repaired != candidate:
            data = _try_load_json_dict(repaired)
            if data is not None:
                return data
            data = _try_load_json_dict(_escape_inner_quotes(repaired))
            if data is not None:
                return data
    return None


def _repair_truncated_json(text: str) -> str:
    """Close open strings / brackets so a truncated LLM JSON can still parse.

    Typical failure: output cuts off inside ``detail`` after ``table`` is complete.
    """
    if not text or not text.lstrip().startswith("{"):
        return text

    stack: list[str] = []
    in_string = False
    escape = False
    out: list[str] = []

    for ch in text:
        out.append(ch)
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append(ch)
        elif ch == "}":
            if stack and stack[-1] == "{":
                stack.pop()
        elif ch == "]":
            if stack and stack[-1] == "[":
                stack.pop()

    if in_string:
        out.append('"')

    # Drop dangling incomplete key/value after last safe comma/colon boundary
    closed = "".join(out).rstrip()
    # Remove trailing commas before we close brackets
    while closed and closed[-1] in ",:":
        closed = closed[:-1].rstrip()

    closers = []
    for opener in reversed(stack):
        closers.append("]" if opener == "[" else "}")
    closed = closed + "".join(closers)

    # Clean ",}" / ",]" introduced by truncation
    prev = None
    while prev != closed:
        prev = closed
        closed = re.sub(r",\s*}", "}", closed)
        closed = re.sub(r",\s*]", "]", closed)
    return closed


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\r?\n", "", cleaned)
        cleaned = re.sub(r"\r?\n```\s*$", "", cleaned)
    return cleaned.strip()


def _try_load_json_dict(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _escape_inner_quotes(text: str) -> str:
    """Escape unescaped ASCII quotes that appear inside JSON string values.

    LLMs often write: "thesis": "...代表了\"自适应\"..." without backslashes.
    Heuristic: a quote closes a string only if the next non-space char is
    one of , } ] : or end-of-text.
    """
    out: list[str] = []
    in_string = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and in_string and i + 1 < n:
            out.append(ch)
            out.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            if not in_string:
                in_string = True
                out.append(ch)
            else:
                j = i + 1
                while j < n and text[j] in " \t\r\n":
                    j += 1
                nxt = text[j] if j < n else ""
                if nxt in ",}]:":
                    in_string = False
                    out.append(ch)
                elif nxt == "" and j >= n:
                    in_string = False
                    out.append(ch)
                else:
                    out.append('\\"')
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _short_name(filename: str) -> str:
    stem = Path(filename).stem
    if "_" in stem:
        return stem.split("_")[0]
    # "HierarchicalMamba A Multi-Scale ..." → HierarchicalMamba
    first = stem.split()[0] if stem.split() else stem
    return first


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", "<br>")


def _merge_hits(
    primary: Sequence[RetrievalResult],
    extra: Sequence[RetrievalResult],
) -> list[RetrievalResult]:
    seen = {h.record.id for h in primary}
    merged = list(primary)
    for hit in extra:
        if hit.record.id in seen:
            continue
        seen.add(hit.record.id)
        merged.append(hit)
    return merged
