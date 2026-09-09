"""
backend/rag/query_transform.py — Query transformation for hybrid retrieval.

Vague queries (short or hedge-word) use HyDE: the LLM writes a hypothetical
editorial answer which is then embedded/searched instead of the raw query.
Specific queries use multi-query: 2–3 LLM reformulations are searched in
parallel and fused via RRF. is_vague_query() is a pure heuristic — no LLM call.
"""

from __future__ import annotations

import logging
import re

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage

from backend.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Vague-query heuristics
# ---------------------------------------------------------------------------

_VAGUE_WORDS = re.compile(
    r"\b(stuck|hint|help|don'?t get(?: it)?|confused|lost|clueless|"
    r"not sure|no idea|what to do|where to start|how to approach)\b",
    re.IGNORECASE,
)

_SHORT_WORD_THRESHOLD = 6  # fewer than this many words → treat as vague


def is_vague_query(text: str) -> bool:
    """Return True if the query should use HyDE (short or contains hedge words)."""
    word_count = len(text.split())
    if word_count < _SHORT_WORD_THRESHOLD:
        return True
    if _VAGUE_WORDS.search(text):
        return True
    return False


# ---------------------------------------------------------------------------
# LLM helpers (async, Gemini via langchain-google-genai)
# ---------------------------------------------------------------------------

def _get_llm() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=settings.GEMINI_MODEL_NAME,
        google_api_key=settings.GEMINI_API_KEY,
        temperature=0.3,
    )


async def generate_hyde(query: str) -> str:
    """
    Generate a short *hypothetical answer* for a vague query.

    Falls back to the original query on any LLM error.
    """
    prompt = (
        "You are helping a student practising LeetCode problems.\n"
        "The student sent this vague message: \"{query}\"\n\n"
        "Write a SHORT (2-4 sentence) hypothetical LeetCode editorial answer "
        "that would be relevant to what the student is probably asking about. "
        "Focus on algorithm patterns (e.g. sliding window, two pointers, DP). "
        "Do NOT mention the student. Output only the editorial text, nothing else."
    ).format(query=query)

    try:
        llm = _get_llm()
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        text = (response.content or "").strip()
        if not text:
            raise ValueError("Empty HyDE response")
        logger.debug("HyDE generated (%d chars) for query: %r", len(text), query[:60])
        return text
    except Exception as exc:
        logger.warning("HyDE generation failed — falling back to raw query: %s", exc)
        return query


async def generate_multi_query(query: str, n: int = 3) -> list[str]:
    """
    Generate *n* semantically varied reformulations of *query*.

    Always includes the original query. Falls back to ``[query]`` on error.
    """
    prompt = (
        "You are helping improve a semantic search system for LeetCode problems.\n"
        "Original question: \"{query}\"\n\n"
        "Write {n} different reformulations of this question that preserve the "
        "original intent but use different wording, synonyms, or perspectives. "
        "Each reformulation on its own line. No numbering, no preamble."
    ).format(query=query, n=n)

    try:
        llm = _get_llm()
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        raw = (response.content or "").strip()
        if not raw:
            raise ValueError("Empty multi-query response")

        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        seen: set[str] = {query.strip()}
        reformulations: list[str] = [query]
        for line in lines:
            if line not in seen:
                seen.add(line)
                reformulations.append(line)

        logger.debug(
            "Multi-query generated %d variants for query: %r",
            len(reformulations) - 1,
            query[:60],
        )
        return reformulations[:n + 1]

    except Exception as exc:
        logger.warning("Multi-query generation failed — using raw query only: %s", exc)
        return [query]
