"""Report Reviewer — Generate → Check → Fix.

Rule-based checks first; optional LLM rewrite when hard errors remain.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Sequence

from app.rag.compare import CompareReport, parse_compare_json
from app.rag.qa import SupportsChat

_CITE_RE = re.compile(r"\[(\d+)\]")
# Concrete numbers only. Bare “OA” / tiny train-split ratios (4%/8%) are not errors.
_PCT_METRIC_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PARAM_METRIC_RE = re.compile(r"\b[\d.]+\s*M\b|\bFLOPs?\b\s*[=:]?\s*[\d.]+", re.I)
_STRONG_RE = re.compile(r"(提出|达到|提升|优于|SOTA|首次|显著)")
_SENT_SPLIT = re.compile(r"(?<=[。！？；\n])")


def _has_reportable_metric(text: str) -> bool:
    """True when text has OA-like % or param/FLOP figures that need grounding."""
    for m in _PCT_METRIC_RE.finditer(text or ""):
        raw = m.group(1)
        val = float(raw)
        # Train splits are usually small ints; accuracy is xx.xx or high %.
        if "." in raw or val >= 40:
            return True
    return bool(_PARAM_METRIC_RE.search(text or ""))


@dataclass
class ReviewIssue:
    severity: str  # error | warn
    code: str
    message: str
    location: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewReport:
    ok: bool
    issues: list[ReviewIssue] = field(default_factory=list)
    fixed: bool = False
    fix_mode: str = "none"  # none | rules | llm
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "issues": [i.to_dict() for i in self.issues],
            "fixed": self.fixed,
            "fix_mode": self.fix_mode,
            "summary": self.summary,
            "error_count": sum(1 for i in self.issues if i.severity == "error"),
            "warn_count": sum(1 for i in self.issues if i.severity == "warn"),
        }


@dataclass
class ReviewedCompare:
    report: CompareReport
    review: ReviewReport


class ReportReviewer:
    """Check a CompareReport against its evidence; optionally auto-fix."""

    def __init__(
        self,
        llm: SupportsChat | None = None,
        *,
        auto_fix: bool = True,
        use_llm_fix: bool = True,
        paper_facts: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.llm = llm
        self.auto_fix = auto_fix
        self.use_llm_fix = use_llm_fix
        self.paper_facts = paper_facts or {}

    def review(self, report: CompareReport) -> ReviewedCompare:
        issues = self.check(report)
        if not issues:
            return ReviewedCompare(
                report=report,
                review=ReviewReport(
                    ok=True,
                    issues=[],
                    summary="通过核验：未发现明显引用/指标问题。",
                ),
            )

        fixed_report = report
        fix_mode = "none"
        if self.auto_fix:
            fixed_report, fix_mode = self.fix(report, issues)

        # Re-check after fix (informational; keep original issue list + note)
        post = self.check(fixed_report) if fix_mode != "none" else issues
        hard_left = [i for i in post if i.severity == "error"]
        ok = len(hard_left) == 0
        summary = _summarize(issues, fix_mode, ok, len(hard_left))
        return ReviewedCompare(
            report=fixed_report,
            review=ReviewReport(
                ok=ok,
                issues=issues if fix_mode == "none" else post,
                fixed=fix_mode != "none",
                fix_mode=fix_mode,
                summary=summary,
            ),
        )

    def check(self, report: CompareReport) -> list[ReviewIssue]:
        valid_ids = {c.index for c in report.citations}
        evidence_blob = " ".join(c.snippet for c in report.citations)
        issues: list[ReviewIssue] = []

        texts = _iter_text_fields(report)
        for location, text in texts:
            if not text or text in {"Not found in evidence", "证据不足，无法判断。"}:
                continue
            # Fact-bank table cells are authoritative; do not demand [n].
            if _is_fact_cell(text):
                for m in _CITE_RE.finditer(text):
                    n = int(m.group(1))
                    if n not in valid_ids:
                        issues.append(
                            ReviewIssue(
                                severity="error",
                                code="invalid_citation",
                                message=f"引用 [{n}] 不在证据列表中",
                                location=location,
                            )
                        )
                continue

            # Invalid citation ids
            for m in _CITE_RE.finditer(text):
                n = int(m.group(1))
                if n not in valid_ids:
                    issues.append(
                        ReviewIssue(
                            severity="error",
                            code="invalid_citation",
                            message=f"引用 [{n}] 不在证据列表中",
                            location=location,
                        )
                    )

            for sent in _split_sentences(text):
                if _is_fact_backed(sent, self.paper_facts):
                    continue
                cites = [int(x) for x in _CITE_RE.findall(sent)]
                has_metric = _has_reportable_metric(sent)
                strong = bool(_STRONG_RE.search(sent))
                if has_metric and not cites:
                    issues.append(
                        ReviewIssue(
                            severity="error",
                            code="uncited_metric",
                            message=f"含指标但无引用：{sent[:80]}",
                            location=location,
                        )
                    )
                elif strong and not cites and len(sent) > 18:
                    issues.append(
                        ReviewIssue(
                            severity="warn",
                            code="uncited_claim",
                            message=f"强表述缺少引用：{sent[:80]}",
                            location=location,
                        )
                    )

        _ = evidence_blob  # reserved for stricter number matching later

        if self.paper_facts:
            from app.services.paper_facts import fact_conflict_issues

            for raw in fact_conflict_issues(report, self.paper_facts):
                issues.append(
                    ReviewIssue(
                        severity=raw.get("severity") or "error",
                        code=raw.get("code") or "fact_conflict",
                        message=raw.get("message") or "与事实层冲突",
                        location=raw.get("location") or "",
                    )
                )
        return _dedupe_issues(issues)

    def fix(
        self, report: CompareReport, issues: Sequence[ReviewIssue]
    ) -> tuple[CompareReport, str]:
        """Return (possibly fixed report, fix_mode)."""
        hard = [i for i in issues if i.severity == "error"]
        if not hard and not any(i.code == "uncited_claim" for i in issues):
            return report, "none"

        # Always apply deterministic softening first
        softened = _rule_fix(report, issues, paper_facts=self.paper_facts)

        # Optional LLM rewrite when errors remain after rules
        remaining = self.check(softened)
        hard_left = [i for i in remaining if i.severity == "error"]
        if (
            hard_left
            and self.use_llm_fix
            and self.llm is not None
        ):
            try:
                rewritten = self._llm_fix(softened, hard_left)
                if rewritten is not None:
                    return rewritten, "llm"
            except Exception:  # noqa: BLE001 — fall back to rules
                pass
        return softened, "rules"

    def _llm_fix(
        self, report: CompareReport, issues: Sequence[ReviewIssue]
    ) -> CompareReport | None:
        assert self.llm is not None
        evidence = "\n".join(
            f"[{c.index}] {c.source} | {c.section} | {c.snippet}"
            for c in report.citations[:40]
        )
        issue_lines = "\n".join(
            f"- ({i.severity}) {i.code} @ {i.location}: {i.message}" for i in issues[:30]
        )
        payload = {
            "thesis": report.thesis,
            "analysis": report.analysis,
            "matrix": report.matrix or [],
            "table": report.table,
            "detail": report.detail,
            "cross_summary": report.cross_summary,
        }
        facts_note = ""
        if self.paper_facts:
            from app.services.paper_facts import format_facts_block

            facts_note = (
                "\n\nFact Bank (must not contradict; label ablation if used):\n"
                + format_facts_block(self.paper_facts)
            )
        messages = [
            {
                "role": "system",
                "content": (
                    "你是科研报告审稿人。根据问题清单修正 JSON。"
                    "只能使用证据中的信息；无法支持的句子改为“证据不足，无法判断”。"
                    "主结果 OA 与消融 OA 不得混用；冲突时以 Fact Bank 的 main 为准。"
                    "保留可用的 [n] 引用；禁止编造新数字。只输出 JSON。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Issues:\n{issue_lines}\n\nEvidence:\n{evidence}"
                    f"{facts_note}\n\n"
                    f"Current JSON:\n{json.dumps(payload, ensure_ascii=False)}\n\n"
                    "Output corrected JSON with the same schema keys."
                ),
            },
        ]
        raw = self.llm.chat(messages, temperature=0.1, max_tokens=8192)
        parsed = parse_compare_json(raw, report.papers, report.dimensions)
        if "not valid JSON" in str(parsed.get("thesis") or ""):
            return None
        return replace(
            report,
            thesis=parsed["thesis"],
            analysis=parsed["analysis"],
            table=parsed["table"],
            detail=parsed["detail"],
            cross_summary=parsed["cross_summary"],
            matrix=parsed.get("matrix") or report.matrix,
            raw_answer=report.raw_answer,
        )


def _is_fact_backed(text: str, paper_facts: dict[str, dict[str, Any]] | None) -> bool:
    """Numbers already grounded by Fact Bank markers or exact fact OA values."""
    from app.services.paper_facts import is_fact_marked, sentence_oas_covered_by_facts

    if is_fact_marked(text):
        return True
    if paper_facts and sentence_oas_covered_by_facts(text, paper_facts):
        return True
    return False


def _is_fact_cell(text: str) -> bool:
    """True for deterministic fact-bank table/detail cells (skip field-level checks)."""
    from app.services.paper_facts import is_fact_marked

    if "〔fact〕" in (text or ""):
        return True
    # LLM often writes short cells like "主OA：…[Fact Bank]"
    if is_fact_marked(text) and len(text) < 420:
        return True
    return False


def _iter_text_fields(report: CompareReport) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = [("thesis", report.thesis or "")]
    for k, v in (report.analysis or {}).items():
        out.append((f"analysis.{k}", v or ""))
    for dim, row in (report.table or {}).items():
        for paper, cell in (row or {}).items():
            out.append((f"table.{dim}.{paper}", cell or ""))
    for dim, row in (report.detail or {}).items():
        if isinstance(row, dict):
            for paper, cell in row.items():
                out.append((f"detail.{dim}.{paper}", str(cell or "")))
        else:
            out.append((f"detail.{dim}", str(row)))
    for i, row in enumerate(report.matrix or []):
        if isinstance(row, dict):
            out.append((f"matrix[{i}].reason", str(row.get("reason") or "")))
    for dim, text in (report.cross_summary or {}).items():
        out.append((f"cross.{dim}", text or ""))
    return out


def _split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENT_SPLIT.split(text) if p and p.strip()]


def _rule_fix(
    report: CompareReport,
    issues: Sequence[ReviewIssue],
    *,
    paper_facts: dict[str, dict[str, Any]] | None = None,
) -> CompareReport:
    """Deterministic soft fix: drop invalid cites; hedge uncited metric sentences."""
    valid = {c.index for c in report.citations}
    facts = paper_facts or {}

    def scrub(text: str, location: str) -> str:
        if not text:
            return text
        # Leave fact-bank / Fact Bank grounded text untouched (no “证据不足” hedge).
        if _is_fact_cell(text) or _is_fact_backed(text, facts):
            def repl_keep(m: re.Match[str]) -> str:
                n = int(m.group(1))
                return m.group(0) if n in valid else ""

            return re.sub(r"[ \t]{2,}", " ", _CITE_RE.sub(repl_keep, text)).strip()
        # Remove invalid citations
        def repl(m: re.Match[str]) -> str:
            n = int(m.group(1))
            return m.group(0) if n in valid else ""

        cleaned = _CITE_RE.sub(repl, text)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

        # Hedge uncited metric sentences (unless fact-backed)
        parts = []
        for sent in _split_sentences(cleaned):
            cites = _CITE_RE.findall(sent)
            if (
                _has_reportable_metric(sent)
                and not cites
                and not _is_fact_backed(sent, facts)
            ):
                if "证据不足" not in sent:
                    sent = sent.rstrip("。；") + "（证据不足，未核验指标）。"
            parts.append(sent)
        # Preserve rough structure
        if "\n" in cleaned:
            return "\n".join(parts)
        return "".join(
            p if p.endswith(("。", "！", "？", "；", ".", "!", "?", "）")) else p + "。"
            for p in parts
        )

    analysis = {k: scrub(v, f"analysis.{k}") for k, v in (report.analysis or {}).items()}
    table: dict[str, dict[str, str]] = {}
    for dim, row in (report.table or {}).items():
        table[dim] = {
            p: scrub(c, f"table.{dim}.{p}") for p, c in (row or {}).items()
        }
    detail: dict[str, dict[str, str]] = {}
    for dim, row in (report.detail or {}).items():
        if isinstance(row, dict):
            detail[dim] = {
                p: scrub(str(c), f"detail.{dim}.{p}") for p, c in row.items()
            }
        else:
            detail[dim] = {}

    matrix = []
    for i, row in enumerate(report.matrix or []):
        if isinstance(row, dict):
            r = dict(row)
            r["reason"] = scrub(str(r.get("reason") or ""), f"matrix[{i}].reason")
            matrix.append(r)
        else:
            matrix.append(row)

    cross = {
        k: scrub(v, f"cross.{k}") for k, v in (report.cross_summary or {}).items()
    }
    return replace(
        report,
        thesis=scrub(report.thesis or "", "thesis"),
        analysis=analysis,
        table=table,
        detail=detail,
        matrix=matrix,
        cross_summary=cross,
    )


def _dedupe_issues(issues: Sequence[ReviewIssue]) -> list[ReviewIssue]:
    seen: set[tuple[str, str, str]] = set()
    out: list[ReviewIssue] = []
    for i in issues:
        key = (i.severity, i.code, i.message[:120])
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out


def _summarize(
    issues: Sequence[ReviewIssue], fix_mode: str, ok: bool, hard_left: int
) -> str:
    errors = sum(1 for i in issues if i.severity == "error")
    warns = sum(1 for i in issues if i.severity == "warn")
    if not issues:
        return "通过核验。"
    base = f"发现 {errors} 个错误、{warns} 个警告"
    if fix_mode == "none":
        return base + "；未自动修复。"
    if ok:
        return base + f"；已通过 {fix_mode} 修复并通过复检。"
    return base + f"；已尝试 {fix_mode} 修复，仍剩 {hard_left} 个错误。"
