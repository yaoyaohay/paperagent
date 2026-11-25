"""Hard literature-scope projection (docs + texts + vector index)."""

from __future__ import annotations

from typing import Iterable

from paperqa import Docs
from paperqa.llms import NumpyVectorStore

from app.engines.paperqa2.types import ScopeReport


def project_docs(source: Docs, allowed_dockeys: Iterable[str]) -> Docs:
    allowed = {str(x) for x in allowed_dockeys}
    deleted = {str(x) for x in source.deleted_dockeys}
    scoped = Docs(name=f"{source.name}-scoped")
    for dockey, doc in source.docs.items():
        if str(dockey) in allowed and str(dockey) not in deleted:
            scoped.docs[dockey] = doc
            scoped.docnames.add(doc.docname)
    scoped.texts = [
        t
        for t in source.texts
        if str(t.doc.dockey) in allowed and str(t.doc.dockey) not in deleted
    ]
    scoped.texts_index = NumpyVectorStore()
    return scoped


async def rebuild_scoped_index(scoped: Docs) -> Docs:
    if not scoped.texts:
        scoped.texts_index = NumpyVectorStore()
        return scoped
    if any(t.embedding is None for t in scoped.texts):
        raise RuntimeError(
            "Scoped Docs contains texts without embeddings; re-ingest required."
        )
    store = NumpyVectorStore()
    await store.add_texts_and_embeddings(scoped.texts)
    scoped.texts_index = store
    return scoped


def assert_docs_scoped(docs: Docs, allowed_dockeys: Iterable[str]) -> ScopeReport:
    allowed = {str(x) for x in allowed_dockeys}
    docs_keys = {str(k) for k in docs.docs}
    text_keys = {str(t.doc.dockey) for t in docs.texts}
    index_keys: set[str] = set()
    index_texts = getattr(docs.texts_index, "texts", None) or []
    for t in index_texts:
        dockey = getattr(getattr(t, "doc", None), "dockey", None)
        if dockey is not None:
            index_keys.add(str(dockey))
    leaks_docs = docs_keys - allowed
    leaks_texts = text_keys - allowed
    leaks_index = index_keys - allowed
    return ScopeReport(
        ok=not leaks_docs and not leaks_texts and not leaks_index,
        allowed=tuple(sorted(allowed)),
        docs_keys=tuple(sorted(docs_keys)),
        text_keys=tuple(sorted(text_keys)),
        index_keys=tuple(sorted(index_keys)),
        leaks_docs=tuple(sorted(leaks_docs)),
        leaks_texts=tuple(sorted(leaks_texts)),
        leaks_index=tuple(sorted(leaks_index)),
        n_docs=len(docs.docs),
        n_texts=len(docs.texts),
        n_index=len(index_texts),
    )
