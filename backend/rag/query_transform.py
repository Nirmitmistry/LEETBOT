from __future__ import annotations

import logging
import re

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

_VAGUE_WORDS = re.compile(
    r"\b(stuck|hint|help|don'?t get(?: it)?|confused|lost|clueless|"
    r"not sure|no idea|what to do|where to start|how to approach)\b",
    re.IGNORECASE,
)

_SHORT_WORD_THRESHOLD = 6


def is_vague_query(text: str) -> bool:
    if len(text.split()) < _SHORT_WORD_THRESHOLD:
        return True
    return bool(_VAGUE_WORDS.search(text))


async def _rewrite(prompt: str) -> str:
    # Keep the rewrite independent of the larger answer-generation model.
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent"
    async with httpx.AsyncClient(timeout=14) as client:
        response = await client.post(
            url,
            headers={"x-goog-api-key": settings.GEMINI_API_KEY},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": 256, "thinkingConfig": {"thinkingLevel": "minimal"}},
            },
        )
        response.raise_for_status()
        parts = response.json()["candidates"][0]["content"]["parts"]
        return " ".join(part.get("text", "") for part in parts if not part.get("thought")).strip()


async def generate_hyde(query: str) -> str:
    prompt = (
        "You are helping a student practising LeetCode problems.\n"
        "The student sent this vague message: \"{query}\"\n\n"
        "Write a SHORT (1-2 sentence) hypothetical LeetCode editorial answer "
        "that would be relevant to what the student is probably asking about. "
        "Focus on algorithm patterns (e.g. sliding window, two pointers, DP). "
        "Do NOT mention the student. Output only the editorial text, nothing else."
    ).format(query=query)

    try:
        text = await _rewrite(prompt)
        if not text:
            raise ValueError("Empty HyDE response")
        logger.info("HyDE generated (%d chars)", len(text))
        return text
    except Exception as exc:
        logger.warning("HyDE generation failed — falling back to raw query: %s", exc)
        return query


async def generate_multi_query(query: str, n: int = 3) -> list[str]:
    prompt = (
        "You are helping improve a semantic search system for LeetCode problems.\n"
        "Original question: \"{query}\"\n\n"
        "Write {n} different reformulations of this question that preserve the "
        "original intent but use different wording, synonyms, or perspectives. "
        "Limit each to 12 words. Each reformulation on its own line. No numbering, no preamble."
    ).format(query=query, n=n)

    try:
        raw = await _rewrite(prompt)
        if not raw:
            raise ValueError("Empty multi-query response")

        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        seen: set[str] = {query.strip()}
        reformulations: list[str] = [query]
        for line in lines:
            if line not in seen:
                seen.add(line)
                reformulations.append(line)

        logger.info("Multi-query generated %d variants", len(reformulations) - 1)
        return reformulations[:n + 1]

    except Exception as exc:
        logger.warning("Multi-query generation failed — using raw query only: %s", exc)
        return [query]
