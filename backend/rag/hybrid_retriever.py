"""
backend/rag/hybrid_retriever.py — Hybrid dense + sparse retrieval with RRF.

Pipeline: optional query transform (HyDE / multi-query) → parallel Chroma
dense + BM25 sparse searches per query variant → Reciprocal Rank Fusion.
RRF is used over score blending because dense and BM25 scores are on
incompatible scales; RRF depends only on rank position (Cormack et al., 2009).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document
from pymongo.database import Database

from backend.config import settings
from backend.rag import bm25_index
from backend.rag.query_transform import generate_hyde, generate_multi_query, is_vague_query

logger = logging.getLogger(__name__)

# RRF constant — standard value from the original paper; larger k reduces the
# impact of very high-ranked documents from a single result list.
_RRF_K = 60


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _doc_key(doc: Document) -> str:
    """Stable dedup key: prefers doc_id metadata, falls back to content hash."""
    doc_id = doc.metadata.get("doc_id")
    if doc_id:
        return str(doc_id)
    return hashlib.md5(doc.page_content.encode(), usedforsecurity=False).hexdigest()


def _rrf_fuse(result_lists: list[list[Document]]) -> list[Document]:
    """Merge ranked lists with Reciprocal Rank Fusion; dedup by _doc_key."""
    scores: dict[str, float] = {}
    best_doc: dict[str, Document] = {}

    for ranked_list in result_lists:
        for rank, doc in enumerate(ranked_list, start=1):
            key = _doc_key(doc)
            rrf_contribution = 1.0 / (_RRF_K + rank)
            scores[key] = scores.get(key, 0.0) + rrf_contribution
            if key not in best_doc:
                best_doc[key] = doc

    sorted_keys = sorted(scores, key=lambda k: scores[k], reverse=True)
    return [best_doc[k] for k in sorted_keys]


async def _dense_retrieve(
    query: str,
    chroma: Chroma,
    k: int,
    chroma_filter: dict[str, Any] | None,
) -> list[Document]:
    """Run a single dense similarity_search against Chroma (thread-pool)."""
    loop = asyncio.get_event_loop()

    def _search() -> list[Document]:
        kwargs: dict[str, Any] = {"query": query, "k": k}
        if chroma_filter:
            kwargs["filter"] = chroma_filter
        return chroma.similarity_search(**kwargs)

    try:
        return await loop.run_in_executor(None, _search)
    except Exception as exc:
        logger.error("Dense retrieval failed for query %r: %s", query[:60], exc)
        return []


def _sparse_retrieve(query: str, k: int) -> list[Document]:
    """Run BM25 retrieval synchronously (no I/O — pure CPU)."""
    if not bm25_index.is_ready():
        logger.debug("BM25 index not ready — skipping sparse leg")
        return []
    return bm25_index.bm25_retrieve(query, k=k)


# ---------------------------------------------------------------------------
# Public async entry-point
# ---------------------------------------------------------------------------

async def hybrid_retrieve(
    query: str,
    chroma: Chroma,
    *,
    use_hybrid: bool | None = None,
    use_query_transform: bool | None = None,
    candidate_k: int | None = None,
    chroma_filter: dict[str, Any] | None = None,
) -> list[Document]:
    """
    Run hybrid dense + sparse retrieval and return up to candidate_k docs by RRF score.
    Called by retrieve_and_rerank; results are passed to the cross-encoder reranker.
    """
    do_hybrid = use_hybrid if use_hybrid is not None else settings.HYBRID_RETRIEVAL
    do_transform = (
        use_query_transform
        if use_query_transform is not None
        else settings.QUERY_TRANSFORM
    )
    k = candidate_k if candidate_k is not None else settings.HYBRID_CANDIDATE_K

    # Per-leg fetch size: fetch more so fusion has enough material.
    per_leg_k = max(k, 20)

    # ── Step 1: Build query list via transformation ──────────────────────────
    if do_transform:
        if is_vague_query(query):
            hyde_text = await generate_hyde(query)
            # For HyDE: embed the synthetic answer; also keep original for BM25
            query_variants_dense = [hyde_text]
            query_variants_sparse = [hyde_text, query]  # raw query helps BM25
            logger.debug("Query transform: HyDE applied for vague query")
        else:
            query_variants_dense = await generate_multi_query(query, n=2)
            query_variants_sparse = query_variants_dense  # same set for BM25
            logger.debug(
                "Query transform: multi-query generated %d variants",
                len(query_variants_dense),
            )
    else:
        query_variants_dense = [query]
        query_variants_sparse = [query]

    # ── Step 2: Gather all retrieval tasks concurrently ─────────────────────
    dense_tasks = [
        _dense_retrieve(q, chroma, per_leg_k, chroma_filter)
        for q in query_variants_dense
    ]

    dense_results: list[list[Document]] = await asyncio.gather(*dense_tasks)

    # BM25 is CPU-bound sync — run in thread-pool to avoid blocking the loop
    if do_hybrid:
        loop = asyncio.get_event_loop()
        sparse_results: list[list[Document]] = await asyncio.gather(
            *[
                loop.run_in_executor(None, _sparse_retrieve, q, per_leg_k)
                for q in query_variants_sparse
            ]
        )
    else:
        sparse_results = []

    # ── Step 3: RRF fusion across all result lists ───────────────────────────
    all_lists: list[list[Document]] = list(dense_results)
    if sparse_results:
        all_lists.extend(sparse_results)

    fused = _rrf_fuse(all_lists)

    logger.debug(
        "Hybrid retrieve — dense legs: %d, sparse legs: %d, "
        "fused candidates: %d → returning top %d",
        len(dense_results),
        len(sparse_results),
        len(fused),
        k,
    )

    return fused[:k]
