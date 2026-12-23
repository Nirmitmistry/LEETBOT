from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from backend.config import settings
from backend.rag.lsa import StatementIndex

from langchain_chroma import Chroma
from langchain_core.documents import Document

logger = logging.getLogger(__name__)

_bm25_lock = threading.Lock()
_corpus: list[Document] = []
_bm25_model: Any = None
statement_index: StatementIndex | None = None

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")


def _tokenise(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def warm_bm25_index(chroma: Chroma) -> int:
    """Build (or rebuild) the BM25 index from all Chroma documents. Returns doc count."""
    global _corpus, _bm25_model, statement_index

    try:
        from rank_bm25 import BM25Okapi  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "rank_bm25 is not installed. Run: pip install rank-bm25"
        ) from exc

    try:
        result = chroma._collection.get()
    except Exception as exc:
        logger.error("BM25 warm-up: failed to read Chroma collection — %s", exc)
        return 0

    documents_text: list[str] = result.get("documents") or []
    metadatas: list[dict] = result.get("metadatas") or []

    if not documents_text:
        logger.warning("BM25 warm-up: Chroma collection is empty — sparse index not built")
        return 0

    while len(metadatas) < len(documents_text):
        metadatas.append({})

    new_corpus = [
        Document(page_content=text, metadata=meta)
        for text, meta in zip(documents_text, metadatas)
    ]
    new_model = BM25Okapi([_tokenise(text) for text in documents_text])

    path = Path(settings.CHROMA_PATH) / "statements.npz"
    index = None
    if settings.HYBRID_RETRIEVAL and chroma.embeddings is None and path.exists():
        index = StatementIndex(path, new_corpus)

    with _bm25_lock:
        statement_index = index
        _corpus = new_corpus
        _bm25_model = new_model

    logger.info("BM25 index built — %d chunks indexed", len(new_corpus))
    return len(new_corpus)


def is_ready() -> bool:
    return _bm25_model is not None


def bm25_retrieve(
    query: str, k: int = 20, *, metadata_filter: dict[str, Any] | None = None
) -> list[Document]:
    with _bm25_lock:
        model = _bm25_model
        corpus = _corpus

    if model is None or not corpus:
        logger.debug("BM25 retrieve called but index is not ready — returning empty")
        return []

    tokens = _tokenise(query)
    if not tokens:
        return []

    scores: list[float] = model.get_scores(tokens).tolist()
    criteria = (metadata_filter or {}).items()

    ranked = sorted(
        (
            (score, document)
            for score, document in zip(scores, corpus)
            if score > 0.0 and all(document.metadata.get(key) == value for key, value in criteria)
        ),
        key=lambda x: x[0],
        reverse=True,
    )

    return [doc for _, doc in ranked[:k]]
