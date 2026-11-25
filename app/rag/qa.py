"""Paper QA — retrieve → prompt → LLM → answer + citations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol, Sequence

from app.chunk.chunk_record import ChunkRecord
from app.database.results import RetrievalResult
from app.parser.pdf_parser import PDFParser
from app.chunk.section_chunker import SectionChunker
from app.rag.llm import LLMClient
from app.rag.prompts import build_messages
from app.rag.retriever import Retriever


class SupportsChat(Protocol):
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str: ...


@dataclass(frozen=True)
class Citation:
    index: int
    source: str
    section: str
    page: int | None
    score: float
    chunk_id: str
    snippet: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RAGAnswer:
    answer: str
    citations: list[Citation]
    hits: list[RetrievalResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "citations": [c.to_dict() for c in self.citations],
            "hit_count": len(self.hits),
        }


def index_pdf(path: str, retriever: Retriever, *, paper_id: str) -> list[ChunkRecord]:
    """Parse one PDF, section-chunk it, and add to the retriever index."""
    if not (paper_id or "").strip():
        raise ValueError("paper_id is required for index_pdf")
    parser = PDFParser(path)
    try:
        chunker = SectionChunker(
            parser.full_text,
            source=parser.path.name,
            page_starts=parser.page_starts,
            paper_id=paper_id.strip(),
            skip_references=True,
        )
        records = chunker.to_records()
        retriever.index_records(records)
        return records
    finally:
        parser.close()


def hits_to_citations(hits: Sequence[RetrievalResult]) -> list[Citation]:
    citations: list[Citation] = []
    for i, hit in enumerate(hits, start=1):
        meta = hit.record.metadata
        snippet = hit.record.content.strip().replace("\n", " ")
        if len(snippet) > 220:
            snippet = snippet[:220] + "..."
        citations.append(
            Citation(
                index=i,
                source=meta.source,
                section=(
                    f"{meta.section_id} · {meta.subsection}"
                    if meta.subsection
                    else meta.section_id
                ),
                page=meta.page_start,
                score=hit.score,
                chunk_id=hit.record.id,
                snippet=snippet,
            )
        )
    return citations


class PaperQA:
    """Grounded QA over indexed paper chunks."""

    def __init__(
        self,
        retriever: Retriever | None = None,
        llm: SupportsChat | None = None,
    ) -> None:
        self.retriever = retriever or Retriever()
        self._llm = llm

    @property
    def llm(self) -> SupportsChat:
        if self._llm is None:
            self._llm = LLMClient()
        return self._llm

    def index_pdf(self, path: str, *, paper_id: str) -> list[ChunkRecord]:
        return index_pdf(path, self.retriever, paper_id=paper_id)

    def ask(
        self,
        query: str,
        *,
        top_k: int = 5,
        paper_ids: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        sections: Sequence[str] | None = None,
        temperature: float = 0.2,
        facts_block: str | None = None,
    ) -> RAGAnswer:
        hits = self.retriever.retrieve(
            query,
            top_k=top_k,
            paper_ids=paper_ids,
            sources=sources,
            sections=sections,
        )
        if not hits:
            return RAGAnswer(
                answer="未在已索引资料中检索到相关内容，无法回答。",
                citations=[],
                hits=[],
            )

        messages = build_messages(query, hits, facts_block=facts_block)
        answer = self.llm.chat(messages, temperature=temperature)
        return RAGAnswer(
            answer=answer,
            citations=hits_to_citations(hits),
            hits=list(hits),
        )
