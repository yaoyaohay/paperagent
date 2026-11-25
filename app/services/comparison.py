"""Comparison service — task lifecycle around PaperComparer (user-scoped)."""

from __future__ import annotations

import json
from typing import Sequence

from app.domain.models import ComparisonTask, ReportPayload
from app.infrastructure.pg_repository import PgRepository
from app.infrastructure.user_paths import UserPaths
from app.rag.compare import DEFAULT_DIMENSIONS, CompareReport, PaperComparer, parse_compare_json
from app.rag.qa import Citation
from app.rag.reviewer import ReportReviewer
from app.services.library import PaperLibrary, get_library
from app.services.model_keys import MissingApiConfigError, llm_for_user, user_has_llm_config
from app.services.reporting import document_from_payload_data, render_report


class ComparisonService:
    def __init__(
        self,
        user_id: int,
        library: PaperLibrary | None = None,
        repo: PgRepository | None = None,
    ) -> None:
        self.user_id = int(user_id)
        self.paths = UserPaths.for_user(self.user_id)
        self.library = library or get_library(self.user_id)
        self.repo = repo or self.library.repo

    def available_dimensions(self) -> list[dict[str, str]]:
        return [{"key": d["key"], "title": str(d["title"])} for d in DEFAULT_DIMENSIONS]

    def create_task(
        self,
        paper_ids: Sequence[str],
        dimension_keys: Sequence[str] | None = None,
    ) -> ComparisonTask:
        if not user_has_llm_config(self.user_id, "compare"):
            raise MissingApiConfigError(
                "尚未配置 API。请先在「API 配置」中填写后再生成对比报告。"
            )

        ids = list(paper_ids)
        if not (2 <= len(ids) <= 5):
            raise ValueError("Select 2 to 5 papers")

        papers = []
        for pid in ids:
            paper = self.library.get_paper(pid)
            if paper is None:
                raise ValueError(f"Unknown paper: {pid}")
            papers.append(paper)

        dims = self._resolve_dimensions(dimension_keys)
        titles = [str(d["title"]) for d in dims]
        return self.repo.create_comparison(
            paper_ids=ids,
            paper_names=[p.filename for p in papers],
            dimensions=titles,
        )

    def run_task(self, task_id: str) -> ComparisonTask:
        task = self.repo.get_comparison(task_id)
        if task is None:
            raise ValueError(f"Unknown comparison: {task_id}")

        try:
            self.repo.update_comparison(
                task_id, status="parsing", stage="ensuring papers indexed"
            )
            papers = self.library.ensure_ready(task.paper_ids)

            self.repo.update_comparison(
                task_id, status="retrieving", stage="gathering evidence"
            )
            dims = [d for d in DEFAULT_DIMENSIONS if str(d["title"]) in task.dimensions]
            if not dims:
                dims = list(DEFAULT_DIMENSIONS)

            from app.utils.config import resolve_compare_engine

            compare_engine = resolve_compare_engine()
            llm = llm_for_user(self.user_id, "compare")
            comparer = PaperComparer(
                retriever=self.library.retriever,
                llm=llm,
                user_id=self.user_id,
                evidence_engine=compare_engine,
            )
            sources = [p.filename for p in papers]
            ids = [p.id for p in papers]
            comparer._indexed = list(sources)
            paper_facts = {
                p.filename: (p.meta or {}).get("facts") or {}
                for p in papers
                if (p.meta or {}).get("facts")
            }

            # Stage-2B-1: ensure PaperQA2 Docs exist before evidence gather
            if compare_engine in {"paperqa2", "dual"}:
                self.repo.update_comparison(
                    task_id,
                    status="retrieving",
                    stage="ensuring paperqa2 docs",
                )
                self.library.ensure_paperqa2_ready(ids, force=True)
                print(
                    f"[PaperAgent][Compare] engine={compare_engine} "
                    f"user_id={self.user_id} paper_ids={ids}",
                    flush=True,
                )

            self.repo.update_comparison(
                task_id, status="analyzing", stage="llm compare"
            )
            report = comparer.compare(
                papers=sources,
                dimensions=dims,
                paper_ids=ids,
                paper_facts=paper_facts,
                evidence_engine=compare_engine,
                user_id=self.user_id,
            )
            if comparer.last_evidence_stats:
                print(
                    f"[PaperAgent][Compare] evidence_stats="
                    f"{comparer.last_evidence_stats.get('engine')} "
                    f"hits={comparer.last_evidence_stats.get('total_hits')}",
                    flush=True,
                )

            self.repo.update_comparison(
                task_id, status="reviewing", stage="evidence check"
            )
            reviewer = ReportReviewer(
                llm=comparer.llm,
                auto_fix=True,
                use_llm_fix=True,
                paper_facts=paper_facts,
            )
            reviewed = reviewer.review(report)
            payload = render_report(
                reviewed.report, review=reviewed.review.to_dict()
            )

            # Treat unparseable model output as failure (not a fake "completed")
            thesis = str((payload.data or {}).get("thesis") or reviewed.report.thesis or "")
            if "not valid JSON" in thesis:
                raise RuntimeError(
                    "模型未返回有效 JSON，报告无法填充。请检查 API/模型后重试对比。"
                )

            reports = self.paths.reports
            (reports / f"{task_id}.md").write_text(payload.markdown, encoding="utf-8")
            (reports / f"{task_id}.raw.txt").write_text(
                reviewed.report.raw_answer or "", encoding="utf-8"
            )
            (reports / f"{task_id}.document.json").write_text(
                json.dumps(payload.document, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (reports / f"{task_id}.review.json").write_text(
                json.dumps(payload.review, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            updated = self.repo.update_comparison(
                task_id,
                status="completed",
                stage="done",
                error="",
                report_md=payload.markdown,
                report_json=payload.to_dict(),
            )
            assert updated is not None
            return updated
        except Exception as exc:  # noqa: BLE001
            failed = self.repo.update_comparison(
                task_id,
                status="failed",
                stage="error",
                error=str(exc),
            )
            assert failed is not None
            return failed

    def get_task(self, task_id: str) -> ComparisonTask | None:
        return self.repo.get_comparison(task_id)

    def delete_task(self, task_id: str) -> bool:
        existed = self.repo.get_comparison(task_id) is not None
        if not existed:
            return False
        self.repo.delete_comparison(task_id)
        for suffix in (
            ".md",
            ".raw.txt",
            ".document.json",
            ".review.json",
            ".json",
        ):
            path = self.paths.reports / f"{task_id}{suffix}"
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass
        return True

    def get_report(self, task_id: str) -> ReportPayload | None:
        task = self.repo.get_comparison(task_id)
        if task is None or task.status != "completed":
            return None
        data = task.report_json or {}
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        if not isinstance(inner, dict):
            inner = {}

        healed = self._maybe_heal_report(task, inner)
        if healed is not None:
            return healed

        document = data.get("document") or document_from_payload_data(inner)
        citations = list(data.get("citations") or inner.get("citations") or [])
        review = data.get("review") or inner.get("review") or {}
        if isinstance(document, dict) and review and "review" not in document:
            document = {**document, "review": review}
        return ReportPayload(
            markdown=task.report_md or str(data.get("markdown") or ""),
            data=inner,
            citations=citations,
            document=document if isinstance(document, dict) else {},
            review=review if isinstance(review, dict) else {},
        )

    def _maybe_heal_report(
        self, task: ComparisonTask, inner: dict
    ) -> ReportPayload | None:
        thesis = str(inner.get("thesis") or "")
        raw = str(inner.get("raw_answer") or "")
        if "not valid JSON" not in thesis or not raw.strip():
            return None
        papers = list(task.paper_names or inner.get("papers") or [])
        dims = list(task.dimensions or inner.get("dimensions") or [])
        if len(papers) < 2 or not dims:
            return None
        parsed = parse_compare_json(raw, papers, dims)
        if "not valid JSON" in str(parsed.get("thesis") or ""):
            return None

        cites_raw = list(inner.get("citations") or [])
        citations = [
            Citation(
                index=int(c["index"]),
                source=str(c.get("source") or ""),
                section=str(c.get("section") or ""),
                page=c.get("page"),
                score=float(c.get("score") or 0),
                chunk_id=str(c.get("chunk_id") or ""),
                snippet=str(c.get("snippet") or ""),
            )
            for c in cites_raw
            if "index" in c
        ]
        report = CompareReport(
            papers=papers,
            dimensions=dims,
            thesis=parsed["thesis"],
            analysis=parsed["analysis"],
            table=parsed["table"],
            detail=parsed["detail"],
            cross_summary=parsed["cross_summary"],
            matrix=parsed.get("matrix") or [],
            citations=citations,
            raw_answer=raw,
        )
        payload = render_report(report)
        reports = self.paths.reports
        (reports / f"{task.id}.md").write_text(payload.markdown, encoding="utf-8")
        (reports / f"{task.id}.document.json").write_text(
            json.dumps(payload.document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.repo.update_comparison(
            task.id,
            report_md=payload.markdown,
            report_json=payload.to_dict(),
        )
        return payload

    def _resolve_dimensions(
        self, dimension_keys: Sequence[str] | None
    ) -> list[dict]:
        if not dimension_keys:
            return list(DEFAULT_DIMENSIONS)
        key_set = {k.strip() for k in dimension_keys if k and k.strip()}
        selected = [d for d in DEFAULT_DIMENSIONS if d["key"] in key_set]
        if len(selected) < len(key_set):
            for d in DEFAULT_DIMENSIONS:
                if str(d["title"]) in key_set and d not in selected:
                    selected.append(d)
        return selected or list(DEFAULT_DIMENSIONS)
