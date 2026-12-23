from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document
from pymongo.database import Database

from backend.config import settings
from backend.rag import bm25_index
from backend.rag.lsa import tokens

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_local_cross_encoder():
    try:
        from sentence_transformers import CrossEncoder  # type: ignore
        model = CrossEncoder(settings.RERANKER_LOCAL_MODEL, max_length=512)
        logger.info("CrossEncoder loaded: %s", settings.RERANKER_LOCAL_MODEL)
        return model
    except ImportError as exc:
        raise RuntimeError(
            "sentence-transformers is not installed. "
            "Run: pip install sentence-transformers"
        ) from exc


def _score_local(query: str, docs: list[Document]) -> list[float]:
    cross_encoder = _get_local_cross_encoder()
    pairs = [[query, doc.page_content] for doc in docs]
    return cross_encoder.predict(pairs).tolist()


def _score_cohere(query: str, docs: list[Document]) -> list[float]:
    try:
        import cohere  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "cohere package is not installed. Run: pip install cohere"
        ) from exc

    api_key = settings.COHERE_API_KEY
    if not api_key:
        raise RuntimeError("COHERE_API_KEY is not set but RERANKER_BACKEND=cohere")

    co = cohere.Client(api_key)
    response = co.rerank(
        model="rerank-english-v3.0",
        query=query,
        documents=[doc.page_content for doc in docs],
        top_n=len(docs),
        return_documents=False,
    )

    scores: list[float] = [0.0] * len(docs)
    for result in response.results:
        scores[result.index] = result.relevance_score
    return scores


def _build_full_problem_text(problem: dict) -> str:
    lines: list[str] = []

    title = problem.get("title") or problem.get("slug", "")
    if title:
        lines.append(f"# {title}")

    difficulty = problem.get("difficulty", "")
    tags = problem.get("tags", [])
    if isinstance(tags, list):
        tags_str = ", ".join(tags)
    else:
        tags_str = str(tags)
    if difficulty or tags_str:
        lines.append(f"Difficulty: {difficulty}  |  Tags: {tags_str}")

    statement = (problem.get("problem_statement") or "").strip()
    if statement:
        lines.append("\n## Problem\n" + statement)

    constraints = problem.get("constraints", "")
    if isinstance(constraints, list):
        constraints = "\n".join(constraints)
    constraints = constraints.strip()
    if constraints:
        lines.append("\n## Constraints\n" + constraints)

    examples = problem.get("examples", [])
    if isinstance(examples, list) and examples:
        lines.append("\n## Examples")
        for i, ex in enumerate(examples, 1):
            inp = str(ex.get("input", "")).strip()
            out = str(ex.get("output", "")).strip()
            exp = str(ex.get("explanation", "")).strip()
            parts = [f"**Example {i}**"]
            if inp:
                parts.append(f"Input:  {inp}")
            if out:
                parts.append(f"Output: {out}")
            if exp:
                parts.append(f"Explanation: {exp}")
            lines.append("\n".join(parts))

    hints = problem.get("hints", {})
    if isinstance(hints, dict):
        hint_lines = [
            f"  Stage {n}: {hints[f'stage_{n}'].strip()}"
            for n in range(1, 5)
            if hints.get(f"stage_{n}", "").strip()
        ]
        if hint_lines:
            lines.append("\n## Hints\n" + "\n".join(hint_lines))

    editorial = problem.get("editorial", {})
    if isinstance(editorial, dict):
        editorial_text = (editorial.get("content") or "").strip()
    elif isinstance(editorial, str):
        editorial_text = editorial.strip()
    else:
        editorial_text = ""
    if editorial_text:
        lines.append("\n## Editorial\n" + editorial_text)

    return "\n".join(lines)


def _hydrate_from_mongo(
    chunk_hits: list[Document],
    db: Database,
) -> list[Document]:
    seen: dict[str, Document] = {}
    for chunk in chunk_hits:
        pid = chunk.metadata.get("problem_id")
        if pid and pid not in seen:
            seen[pid] = chunk

    if not seen:
        return []

    int_ids = []
    str_ids = []
    for pid in seen:
        try:
            int_ids.append(int(pid))
        except (ValueError, TypeError):
            str_ids.append(pid)

    query_ids = int_ids if int_ids else str_ids
    problems_col = db[settings.MONGO_PROBLEMS_COLLECTION]
    raw_docs = list(problems_col.find({"_id": {"$in": query_ids}}))

    mongo_lookup: dict[str, dict] = {str(d["_id"]): d for d in raw_docs}

    hydrated: list[Document] = []
    for pid, child_chunk in seen.items():
        raw = mongo_lookup.get(pid)
        if raw is None:
            logger.warning(
                "Parent document not found in MongoDB for problem_id=%s; "
                "falling back to child chunk content",
                pid,
            )
            hydrated.append(child_chunk)
            continue

        full_text = _build_full_problem_text(raw)
        hydrated.append(Document(
            page_content=full_text,
            metadata={
                **child_chunk.metadata,
                "hydrated":   True,
                "problem_id": pid,
            },
        ))

    return hydrated


def _score_lexical(query, docs):
    """Blend fusion rank with normalized matches in title, tags and statement."""
    terms = set(tokens(query))
    phrase = " ".join(tokens(query))
    scores = []
    for rank, doc in enumerate(docs):
        title = " ".join(tokens(doc.metadata.get("slug", "")))
        tags = set(tokens(doc.metadata.get("tags", "")))
        body = set(tokens(doc.page_content[:1500]))
        score = 4 / (rank + 4) + 3 * (phrase == title) + (phrase in title)
        score += (2 * len(terms.intersection(title.split())) + len(terms & tags)
                  + len(terms & body)) / max(1, len(terms))
        scores.append(score)
    return scores


def _rerank_sync(
    query: str,
    docs: list[Document],
    backend: str,
    threshold: float,
    top_n: int,
    preserve_order: bool = False,
) -> list[Document]:
    if not docs:
        return []

    try:
        if backend == "lexical":
            scores = _score_lexical(query, docs)
        elif backend == "cohere":
            scores = _score_cohere(query, docs)
        else:
            scores = _score_local(query, docs)
    except Exception as exc:
        logger.error("Reranker (%s) failed — returning unranked docs: %s", backend, exc)
        return docs[:top_n]

    scored = [(s, d) for s, d in zip(scores, docs) if s >= threshold]
    if not scored:
        logger.warning(
            "All %d candidates fell below threshold %.2f — returning top-%d unfiltered",
            len(docs), threshold, top_n,
        )
        scored = list(zip(scores, docs))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_n]

    logger.info("Reranked candidates=%d selected=%d backend=%s", len(docs), len(top), backend)
    if preserve_order or len(top) <= 2:
        return [d for _, d in top]

    reordered: list[Document | None] = [None] * len(top)
    left, right = 0, len(top) - 1
    for i, (_, doc) in enumerate(top):
        if i % 2 == 0:
            reordered[left] = doc
            left += 1
        else:
            reordered[right] = doc
            right -= 1

    logger.debug(
        "Reranked %d → kept %d (threshold=%.2f, backend=%s)",
        len(docs), len(reordered), threshold, backend,
    )
    return [d for d in reordered if d is not None]


async def retrieve_and_rerank(
    query: str,
    chroma: Chroma,
    db: Database,
    *,
    candidate_k: int | None = None,
    top_n: int | None = None,
    threshold: float | None = None,
    chroma_filter: dict[str, Any] | None = None,
    preserve_order: bool = False,
    use_hybrid: bool | None = None,
    use_query_transform: bool | None = None,
) -> list[Document]:
    """
    Full retrieval pipeline: hybrid/dense retrieval → MongoDB hydration → configured reranker.

    Pass use_hybrid=False or use_query_transform=False to override env defaults
    per-request (useful for A/B testing).
    """
    n = top_n if top_n is not None else settings.RERANKER_TOP_N
    thresh = threshold if threshold is not None else settings.RERANKER_THRESHOLD
    backend = settings.RERANKER_BACKEND

    do_hybrid = use_hybrid if use_hybrid is not None else settings.HYBRID_RETRIEVAL

    if chroma.embeddings is None and not (do_hybrid and bm25_index.statement_index is not None):

        chunk_hits = await asyncio.to_thread(
            bm25_index.bm25_retrieve,
            query,
            candidate_k or settings.RERANKER_CANDIDATE_K,
            metadata_filter=chroma_filter,
        )
    elif do_hybrid:
        from backend.rag.hybrid_retriever import hybrid_retrieve
        chunk_hits = await hybrid_retrieve(
            query=query,
            chroma=chroma,
            use_hybrid=True,
            use_query_transform=use_query_transform,
            candidate_k=settings.HYBRID_CANDIDATE_K,
            chroma_filter=chroma_filter,
        )
        if not chunk_hits and chroma.embeddings is not None:
            logger.warning("Hybrid retrieval returned nothing — falling back to dense-only")
            loop = asyncio.get_event_loop()
            chunk_hits = await loop.run_in_executor(
                None,
                lambda: chroma.similarity_search(
                    query=query,
                    k=candidate_k or settings.RERANKER_CANDIDATE_K,
                    **({"filter": chroma_filter} if chroma_filter else {}),
                ),
            )
    else:
        k = candidate_k if candidate_k is not None else settings.RERANKER_CANDIDATE_K
        loop = asyncio.get_event_loop()
        chunk_hits = await loop.run_in_executor(
            None,
            lambda: chroma.similarity_search(
                query=query,
                k=k,
                **({"filter": chroma_filter} if chroma_filter else {}),
            ),
        )

    hydrated = await asyncio.to_thread(_hydrate_from_mongo, chunk_hits, db)
    if backend == "disabled":
        return hydrated[:n]

    loop = asyncio.get_event_loop()
    reranked = await loop.run_in_executor(
        None,
        _rerank_sync,
        query,
        hydrated,
        backend,
        thresh,
        n,
        preserve_order,
    )

    return reranked
