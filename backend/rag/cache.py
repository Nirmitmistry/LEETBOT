from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from typing import Optional

from langchain_openai import OpenAIEmbeddings

from backend.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_redis_client():
    try:
        import redis  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "redis-py is not installed. Run: pip install redis>=5.0.0"
        ) from exc

    client = redis.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=False,
        socket_connect_timeout=5,
        socket_timeout=5,
    )
    try:
        client.ping()
        logger.info("Redis connected: %s", settings.REDIS_URL.split("@")[-1])
    except Exception as exc:
        logger.warning("Redis connection failed — semantic cache disabled: %s", exc)
        raise RuntimeError(f"Redis unavailable: {exc}") from exc

    return client


def _make_index_name(problem_id: str, stage: int) -> str:
    return f"leetbot:hints:{problem_id}:{stage}"


@lru_cache(maxsize=256)
def _get_semantic_cache(problem_id: str, stage: int):
    try:
        from redisvl.extensions.llmcache import SemanticCache  # type: ignore
    except ImportError:
        logger.warning(
            "redisvl is not installed — semantic cache disabled. "
            "Run: pip install redisvl>=0.3.0"
        )
        return None

    try:
        redis_client = _get_redis_client()
    except RuntimeError as exc:
        logger.warning("Semantic cache disabled: %s", exc)
        return None

    try:
        cache = SemanticCache(
            name=_make_index_name(problem_id, stage),
            redis_client=redis_client,
            distance_threshold=1.0 - settings.SEMANTIC_CACHE_THRESHOLD,
            ttl=settings.SEMANTIC_CACHE_TTL_S,
            vectorizer=_OpenAIVectorizer(),
        )
        return cache
    except Exception as exc:
        logger.warning(
            "SemanticCache init failed for problem=%s stage=%d: %s",
            problem_id, stage, exc,
        )
        return None


class _OpenAIVectorizer:
    """RedisVL vectorizer shim backed by OpenAI embeddings."""

    def __init__(self) -> None:
        self._embedder = OpenAIEmbeddings(
            model=settings.OPENAI_EMBEDDING_MODEL,
            openai_api_key=settings.OPENAI_API_KEY,
        )
        self._dims: int | None = None

    @property
    def dims(self) -> int:
        if self._dims is None:
            self._dims = len(self._embedder.embed_query("probe"))
        return self._dims

    def embed(self, text: str) -> list[float]:
        return self._embedder.embed_query(text)

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return self._embedder.embed_documents(texts)


class HintSemanticCache:
    """
    Async semantic cache for LLM-generated hints, scoped per (problem_id, stage).

    Uses a dedicated Redis HNSW index per scope to prevent cross-problem cache hits.
    Both check and store offload synchronous RedisVL calls to a thread-pool executor.
    """

    async def check(
        self,
        *,
        problem_id: str,
        stage: int,
        query: str,
    ) -> Optional[str]:
        sem_cache = _get_semantic_cache(problem_id, stage)
        if sem_cache is None:
            return None

        loop = asyncio.get_event_loop()
        try:
            results: list[dict] = await loop.run_in_executor(
                None,
                lambda: sem_cache.check(prompt=query),
            )
            if results:
                response_text: str = results[0].get("response", "")
                if response_text:
                    logger.info(
                        "Semantic cache HIT  problem=%s stage=%d (similarity≥%.2f)",
                        problem_id, stage, settings.SEMANTIC_CACHE_THRESHOLD,
                    )
                    return response_text
        except Exception as exc:
            logger.warning("Semantic cache check error — bypassing cache: %s", exc)
        return None

    async def store(
        self,
        *,
        problem_id: str,
        stage: int,
        query: str,
        response: str,
    ) -> None:
        sem_cache = _get_semantic_cache(problem_id, stage)
        if sem_cache is None:
            return

        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: sem_cache.store(prompt=query, response=response),
            )
            logger.info(
                "Semantic cache WRITE problem=%s stage=%d (%d chars, TTL=%ds)",
                problem_id, stage, len(response), settings.SEMANTIC_CACHE_TTL_S,
            )
        except Exception as exc:
            logger.warning("Semantic cache store error — response not cached: %s", exc)
