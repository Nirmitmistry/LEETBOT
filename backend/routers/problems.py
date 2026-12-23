from fastapi import APIRouter, HTTPException, Depends, Query
from pymongo.database import Database

from backend.auth.dependencies import get_current_user
from backend.db import get_db, get_chroma
from backend.models.schemas import ProblemDetail, SearchResponse, ProblemSummary, ComplexityInfo
from backend.problem_search_quota import reserve_problem_search
from backend.rag.bm25_index import bm25_retrieve
from langchain_chroma import Chroma

router = APIRouter()


def _to_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    return []


def _to_summary(doc: dict) -> ProblemSummary:
    return ProblemSummary(
        slug=doc["slug"],
        title=doc["title"],
        difficulty=doc["difficulty"],
        acceptance_rate=doc.get("acceptance_rate", 0.0),
        tags=_to_list(doc.get("tags", [])),
        is_premium=doc.get("is_premium", False),
    )


@router.get("", response_model=SearchResponse)
def get_all_problems(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=2000),
    db: Database = Depends(get_db),
):
    cursor = db["problems"].find({}, {"_id": 0}).skip(skip).limit(limit)
    results = [_to_summary(p) for p in cursor]
    return SearchResponse(results=results, query="")


@router.get("/search", response_model=SearchResponse)
def search_problems(
    q:          str = Query(..., min_length=3, max_length=256, description="Natural language query"),
    top_k:      int = Query(5, ge=1, le=20),
    difficulty: str | None = Query(None),
    current_user: dict = Depends(get_current_user),
    db:         Database = Depends(get_db),
    chroma:     Chroma = Depends(get_chroma),
):
    q = q.strip()
    if len(q) < 3:
        raise HTTPException(status_code=422, detail="Enter at least 3 search characters.")
    reserve_problem_search(db, current_user["user_id"])

    where_filter = {"hint_stage": 0}
    if difficulty:
        where_filter["difficulty"] = difficulty.strip().lower()

    if chroma.embeddings is None:
        docs = bm25_retrieve(q, k=top_k, metadata_filter=where_filter)
    else:
        chroma_filter = (
            {"$and": [{key: value} for key, value in where_filter.items()]}
            if difficulty else where_filter
        )
        docs = chroma.similarity_search(query=q, k=top_k, filter=chroma_filter)

    slugs = [d.metadata.get("slug") for d in docs if d.metadata.get("slug")]
    cursor = db["problems"].find({"slug": {"$in": slugs}}, {"_id": 0})
    results = [_to_summary(p) for p in cursor]

    return SearchResponse(results=results, query=q)


@router.get("/{slug}", response_model=ProblemDetail)
def get_problem(slug: str, db: Database = Depends(get_db)):
    doc = db["problems"].find_one({"slug": slug}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail=f"Problem '{slug}' not found")

    complexity = None
    raw_c = doc.get("complexity")
    if isinstance(raw_c, dict):
        complexity = ComplexityInfo(
            time=raw_c.get("time", "Unknown"),
            space=raw_c.get("space", "Unknown"),
        )
    elif isinstance(raw_c, str) and raw_c.strip():
        complexity = ComplexityInfo(time=raw_c, space="Unknown")

    raw_examples = doc.get("examples", [])
    if isinstance(raw_examples, str):
        raw_examples = [{"raw": raw_examples}]

    return ProblemDetail(
        slug=doc["slug"],
        title=doc["title"],
        difficulty=doc["difficulty"],
        acceptance_rate=doc.get("acceptance_rate", 0.0),
        tags=_to_list(doc.get("tags", [])),
        is_premium=doc.get("is_premium", False),
        problem_statement=doc.get("problem_statement", ""),
        constraints=_to_list(doc.get("constraints", [])),
        examples=raw_examples,
        complexity=complexity,
        similar_problem_ids=_to_list(doc.get("similar_problem_ids", [])),
    )
