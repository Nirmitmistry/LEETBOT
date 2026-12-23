from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from typing import Optional

from backend.config import settings
from backend.embeddings import embedding_metadata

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
    metadata = embedding_metadata()
    return (
        f"leetbot:hints:{metadata['embedding_model']}:"
        f"{metadata['embedding_dimensions']}:{problem_id}:{stage}"
    )


@lru_cache(maxsize=1)
def _get_vectorizer():
    from redisvl.utils.vectorize import GoogleGenAIVectorizer

    return GoogleGenAIVectorizer(
        model=settings.GEMINI_EMBEDDING_MODEL.removeprefix("models/"),
        api_config={"backend": "gemini", "api_key": settings.GEMINI_API_KEY},
        task_type="SEMANTIC_SIMILARITY",
        output_dimensionality=settings.GEMINI_EMBEDDING_DIMENSIONS,
        http_options={"timeout": 5000},
    )


@lru_cache(maxsize=256)
def _get_semantic_cache(problem_id: str, stage: int):
    if not settings.REDIS_URL:
        return None

    try:
        from redisvl.extensions.cache.llm import SemanticCache
        return SemanticCache(
            name=_make_index_name(problem_id, stage),
            redis_client=_get_redis_client(),
            distance_threshold=1.0 - settings.SEMANTIC_CACHE_THRESHOLD,
            ttl=settings.SEMANTIC_CACHE_TTL_S,
            vectorizer=_get_vectorizer(),
        )
    except Exception as exc:
        logger.warning(
            "SemanticCache init failed for problem=%s stage=%d: %s",
            problem_id, stage, exc,
        )
        return None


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
        sem_cache = await asyncio.to_thread(_get_semantic_cache, problem_id, stage)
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
        sem_cache = await asyncio.to_thread(_get_semantic_cache, problem_id, stage)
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
