from __future__ import annotations

import asyncio
import json
import logging
from typing import AsyncIterator

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
from pymongo.database import Database

from backend.auth.dependencies import get_current_user
from backend.config import settings
from backend.db import get_db
from backend.models.schemas import HintRequest, HintResponse
from backend.rag.cache import HintSemanticCache

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_STAGE = 6

_hint_cache = HintSemanticCache()

_STAGE_FIELD: dict[int, str] = {
    1: "hints.stage_1",
    2: "hints.stage_2",
    3: "hints.stage_3",
    4: "hints.stage_4",
    5: "hints.stage_5",
    6: "solutions.python",
}

_STAGE_INSTRUCTION: dict[int, str] = {
    1: "Give a very subtle first hint — just nudge toward the right pattern. No code, no approach.",
    2: "Give a clearer hint about the algorithmic approach (e.g. sliding window, two pointers, DP). No code.",
    3: "Explain the algorithm step by step in plain English. Mention key data structures. No code.",
    4: "Give a detailed walkthrough including edge cases. Pseudocode is fine.",
    5: "Give a final detailed walkthrough of the approach with edge cases. No code.",
    6: "Provide a clean, well-commented C++ solution with time and space complexity analysis and a clear editorial explanation.",
}

_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "You are an expert LeetCode tutor. Be concise, educational, and follow the instruction exactly.",
    ),
    (
        "human",
        (
            "Problem: {title}\n\n"
            "Statement:\n{statement}\n\n"
            "Constraints:\n{constraints}\n\n"
            "Examples:\n{examples}\n\n"
            "---\n"
            "The student is at hint stage {stage} of 5.\n"
            "{instruction}\n"
            "Respond directly. No preamble."
        ),
    ),
])


def _extract_field(doc: dict, field_path: str) -> str | None:
    value = doc
    for key in field_path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value if isinstance(value, str) and value.strip() else None


def _build_prompt_vars(problem: dict, stage: int) -> dict:
    constraints = problem.get("constraints", [])
    if isinstance(constraints, str):
        constraints = [c.strip() for c in constraints.splitlines() if c.strip()]
    constraints_text = "\n".join(f"- {c}" for c in constraints) or "None provided"

    examples = problem.get("examples", [])
    if isinstance(examples, list):
        examples_text = "\n".join(
            f"Input: {e.get('input', '')}  Output: {e.get('output', '')}"
            for e in examples[:2]
        )
    else:
        examples_text = str(examples) if examples else "None provided"

    return {
        "title":       problem.get("title", "Unknown"),
        "statement":   problem.get("problem_statement", ""),
        "constraints": constraints_text,
        "examples":    examples_text,
        "stage":       stage,
        "instruction": _STAGE_INSTRUCTION[stage],
    }


def _make_llm() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=settings.GEMINI_MODEL_NAME,
        google_api_key=settings.GEMINI_API_KEY,
        temperature=0.3,
        streaming=True,
    )


def _call_gemini_sync(problem: dict, stage: int) -> str:
    llm = _make_llm()
    chain = _PROMPT | llm | StrOutputParser()
    return chain.invoke(_build_prompt_vars(problem, stage))


async def _call_gemini_stream(problem: dict, stage: int) -> AsyncIterator[str]:
    llm = _make_llm()
    chain = _PROMPT | llm | StrOutputParser()
    async for chunk in chain.astream(_build_prompt_vars(problem, stage)):
        if chunk:
            yield chunk


def _resolve_session_and_problem(
    slug: str,
    session_id: str,
    user_id: str,
    db: Database,
) -> tuple[dict, dict, int, int]:
    try:
        oid = ObjectId(session_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid session_id format")

    session = db["hint_sessions"].find_one({
        "_id": oid,
        "slug": slug,
        "user_id": user_id,
    })
    if not session:
        raise HTTPException(
            status_code=404,
            detail=f"Session '{session_id}' not found for '{slug}' or unauthorized access.",
        )

    current_stage = session.get("current_stage", 0)
    if current_stage >= MAX_STAGE:
        raise HTTPException(status_code=400, detail="All hint stages already unlocked.")

    problem = db["problems"].find_one({"slug": slug})
    if not problem:
        raise HTTPException(status_code=404, detail=f"Problem '{slug}' not found")

    next_stage = current_stage + 1
    return session, problem, current_stage, next_stage


@router.post("/{slug}", response_model=HintResponse)
async def get_next_hint(
    slug: str,
    body: HintRequest,
    db: Database = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> HintResponse:
    """
    Return the next hint stage for slug.
    Look-up order: semantic cache → MongoDB stored text → Gemini LLM (persisted to both).
    """
    session, problem, _current_stage, next_stage = _resolve_session_and_problem(
        slug, body.session_id, current_user["user_id"], db
    )

    problem_id = str(problem["_id"])
    cache_query = f"stage:{next_stage} problem:{slug}"

    cached = await _hint_cache.check(
        problem_id=problem_id,
        stage=next_stage,
        query=cache_query,
    )
    if cached is not None:
        oid = ObjectId(body.session_id)
        db["hint_sessions"].update_one({"_id": oid}, {"$set": {"current_stage": next_stage}})
        return HintResponse(
            slug=slug,
            stage=next_stage,
            hint=cached,
            is_final=next_stage == MAX_STAGE,
            next_stage=next_stage + 1 if next_stage < MAX_STAGE else None,
            source="cache",
        )

    hint_text = _extract_field(problem, _STAGE_FIELD[next_stage])
    source = "db"

    if not hint_text:
        try:
            loop = asyncio.get_event_loop()
            hint_text = await loop.run_in_executor(None, _call_gemini_sync, problem, next_stage)
            source = "llm"

            db["problems"].update_one(
                {"slug": slug},
                {"$set": {_STAGE_FIELD[next_stage]: hint_text}},
            )
            await _hint_cache.store(
                problem_id=problem_id,
                stage=next_stage,
                query=cache_query,
                response=hint_text,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"LLM fallback failed: {exc}")

    oid = ObjectId(body.session_id)
    db["hint_sessions"].update_one({"_id": oid}, {"$set": {"current_stage": next_stage}})

    return HintResponse(
        slug=slug,
        stage=next_stage,
        hint=hint_text,
        is_final=next_stage == MAX_STAGE,
        next_stage=next_stage + 1 if next_stage < MAX_STAGE else None,
        source=source,
    )


@router.get("/{slug}/stream")
async def stream_next_hint(
    slug: str,
    session_id: str = Query(..., description="Active hint session ID"),
    db: Database = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> StreamingResponse:
    """
    Stream the next hint stage as Server-Sent Events.
    Stage is advanced before streaming begins so mid-stream disconnects don't lose progress.
    The assembled response is persisted to MongoDB and cache after the stream completes.
    """
    session, problem, _current_stage, next_stage = _resolve_session_and_problem(
        slug, session_id, current_user["user_id"], db
    )

    problem_id = str(problem["_id"])

    oid = ObjectId(session_id)
    db["hint_sessions"].update_one({"_id": oid}, {"$set": {"current_stage": next_stage}})

    async def _event_generator() -> AsyncIterator[str]:
        stored = _extract_field(problem, _STAGE_FIELD[next_stage])
        if stored:
            yield f"data: {_sse_escape(stored)}\n\n"
            yield "data: [DONE]\n\n"
            cache_query = f"stage:{next_stage} problem:{slug}"
            await _hint_cache.store(
                problem_id=problem_id,
                stage=next_stage,
                query=cache_query,
                response=stored,
            )
            return

        assembled_chunks: list[str] = []
        try:
            async for token in _call_gemini_stream(problem, next_stage):
                assembled_chunks.append(token)
                yield f"data: {_sse_escape(token)}\n\n"
        except Exception as exc:
            logger.error("Gemini stream error for slug=%s stage=%d: %s", slug, next_stage, exc)
            yield f"event: error\ndata: {_sse_escape(str(exc))}\n\n"
            return

        yield "data: [DONE]\n\n"

        full_response = "".join(assembled_chunks)
        if full_response.strip():
            try:
                db["problems"].update_one(
                    {"slug": slug},
                    {"$set": {_STAGE_FIELD[next_stage]: full_response}},
                )
            except Exception as exc:
                logger.warning("Failed to persist streamed hint to MongoDB: %s", exc)

            cache_query = f"stage:{next_stage} problem:{slug}"
            await _hint_cache.store(
                problem_id=problem_id,
                stage=next_stage,
                query=cache_query,
                response=full_response,
            )

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":        "keep-alive",
        },
    )


def _sse_escape(text: str) -> str:
    """JSON-encode text so newlines are safe in SSE frames. Client decodes with JSON.parse()."""
    return json.dumps(text, ensure_ascii=False)
