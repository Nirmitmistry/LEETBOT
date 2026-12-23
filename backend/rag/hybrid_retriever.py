from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document

from backend.config import settings
from backend.rag import bm25_index
from backend.rag.query_transform import generate_hyde, generate_multi_query, is_vague_query

logger = logging.getLogger(__name__)

_RRF_K = 60


def _doc_key(doc: Document) -> str:
    doc_id = doc.metadata.get("doc_id")
    if doc_id:
        return str(doc_id)
    return hashlib.md5(doc.page_content.encode(), usedforsecurity=False).hexdigest()


def _rrf_fuse(result_lists: list[list[Document]]) -> list[Document]:
    scores: dict[str, float] = {}
    best_doc: dict[str, Document] = {}

    for ranked_list in result_lists:
        for rank, doc in enumerate(ranked_list, start=1):
            key = _doc_key(doc)
            scores[key] = scores.get(key, 0.0) + 1.0 / (_RRF_K + rank)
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
    loop = asyncio.get_event_loop()

    def _search() -> list[Document]:
        if chroma.embeddings is None:
            index = bm25_index.statement_index
            return index.search(query, k, chroma_filter or {}) if index is not None else []
        kwargs: dict[str, Any] = {"query": query, "k": k}
        if chroma_filter:
            kwargs["filter"] = ({"$and": [{key: value} for key, value in chroma_filter.items()]}
                                if len(chroma_filter) > 1 else chroma_filter)
        return chroma.similarity_search(**kwargs)

    try:
        return await loop.run_in_executor(None, _search)
    except Exception as exc:
        logger.error("Dense retrieval failed for query %r: %s", query[:60], exc)
        return []


def _sparse_retrieve(query: str, k: int, criteria) -> list[Document]:
    if not bm25_index.is_ready():
        logger.debug("BM25 index not ready — skipping sparse leg")
        return []
    return bm25_index.bm25_retrieve(query, k=k, metadata_filter=criteria)


def _expand_terms(query):
    aliases = {
        "dp": "dynamic programming", "bfs": "breadth first search",
        "dfs": "depth first search", "bst": "binary search tree",
        "lcs": "longest common subsequence", "lis": "longest increasing subsequence",
        "dsu": "disjoint set union find", "pq": "priority queue heap",
    }
    from backend.rag.lsa import tokens
    return " ".join(aliases.get(term, term) for term in tokens(query))


async def _bounded_transform(task, fallback):
    try:
        return await asyncio.wait_for(task, timeout=15)
    except asyncio.TimeoutError:
        logger.warning("Query transform timed out, keeping original query")
        return fallback


async def hybrid_retrieve(
    query: str,
    chroma: Chroma,
    *,
    use_hybrid: bool | None = None,
    use_query_transform: bool | None = None,
    candidate_k: int | None = None,
    chroma_filter: dict[str, Any] | None = None,
) -> list[Document]:
    do_hybrid = use_hybrid if use_hybrid is not None else settings.HYBRID_RETRIEVAL
    do_transform = (
        use_query_transform
        if use_query_transform is not None
        else settings.QUERY_TRANSFORM
    )
    k = candidate_k if candidate_k is not None else settings.HYBRID_CANDIDATE_K
    per_leg_k = max(k, 20)

    if do_transform:
        if is_vague_query(query):
            hyde_text = await _bounded_transform(generate_hyde(query), query)
            query_variants_dense = list(dict.fromkeys([query, hyde_text]))
            query_variants_sparse = query_variants_dense
            logger.debug("Query transform: HyDE applied for vague query")
        else:
            query_variants_dense = await _bounded_transform(generate_multi_query(query, n=2), [query])
            query_variants_sparse = query_variants_dense
            logger.debug(
                "Query transform: multi-query generated %d variants",
                len(query_variants_dense),
            )
    else:
        query_variants_dense = [query]
        query_variants_sparse = [query]

    if do_transform:
        expanded = _expand_terms(query)
        if expanded and expanded != query.lower() and expanded.split() != query.lower().split():
            query_variants_dense = list(dict.fromkeys([*query_variants_dense, expanded]))
            query_variants_sparse = query_variants_dense

    dense_tasks = [
        _dense_retrieve(q, chroma, per_leg_k, chroma_filter)
        for q in query_variants_dense
    ]
    dense_results: list[list[Document]] = await asyncio.gather(*dense_tasks)

    if do_hybrid:
        loop = asyncio.get_event_loop()
        sparse_results: list[list[Document]] = await asyncio.gather(
            *[
                loop.run_in_executor(None, _sparse_retrieve, q, per_leg_k, chroma_filter)
                for q in query_variants_sparse
            ]
        )
    else:
        sparse_results = []

    all_lists: list[list[Document]] = list(dense_results)
    if sparse_results:
        all_lists.extend(sparse_results)

    fused = _rrf_fuse(all_lists)

    logger.debug(
        "Hybrid retrieve — dense legs: %d, sparse legs: %d, fused: %d → top %d",
        len(dense_results),
        len(sparse_results),
        len(fused),
        k,
    )

    logger.info("Retrieval variants=%d dense=%d sparse=%d fused=%d",
                len(query_variants_dense), sum(map(len, dense_results)),
                sum(map(len, sparse_results)), len(fused))
    return fused[:k]
