import logging
from math import ceil
from time import time_ns

from bson import ObjectId
from fastapi import HTTPException
from pymongo.database import Database
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

REQUESTS_FIELD = "problem_search_requests_ms"
RATE_WINDOW_MS = 60_000
QUOTA_WINDOW_MS = 86_400_000
RATE_LIMIT = 10
DAILY_QUOTA = 100


def _requests_since(cutoff: int) -> dict:
    return {
        "$filter": {
            "input": {"$ifNull": [f"${REQUESTS_FIELD}", []]},
            "as": "request_time",
            "cond": {"$gt": ["$$request_time", cutoff]},
        },
    }


def reserve_problem_search(db: Database, user_id: str) -> None:
    """Reserve one search within both rolling limits before calling retrieval."""
    now = time_ns() // 1_000_000
    windows = ((RATE_WINDOW_MS, RATE_LIMIT), (QUOTA_WINDOW_MS, DAILY_QUOTA))
    user_filter = {"_id": ObjectId(user_id)}
    recent_day = _requests_since(now - QUOTA_WINDOW_MS)

    try:
        # The limit checks and reservation are one write on the existing user
        # document, so concurrent requests cannot reserve the same last slot.
        users = db["users"]
        reservation = users.update_one(
            {
                **user_filter,
                "$expr": {"$and": [
                    {"$lt": [{"$size": _requests_since(now - window)}, limit]}
                    for window, limit in windows
                ]},
            },
            [{"$set": {REQUESTS_FIELD: {"$concatArrays": [recent_day, [now]]}}}],
        )
        if reservation.matched_count:
            return

        user = users.find_one(user_filter, {REQUESTS_FIELD: 1})
    except PyMongoError as exc:
        logger.exception("Could not reserve problem search quota")
        raise HTTPException(status_code=503, detail="Problem search is temporarily unavailable.") from exc

    if user is None:
        raise HTTPException(status_code=401, detail="User no longer exists", headers={"WWW-Authenticate": "Bearer"})

    timestamps = sorted(user.get(REQUESTS_FIELD, []))
    now = time_ns() // 1_000_000
    retry_after_ms = 0
    for window, limit in windows:
        recent = [timestamp for timestamp in timestamps if timestamp > now - window]
        if len(recent) >= limit:
            retry_after_ms = max(retry_after_ms, recent[-limit] + window - now)

    raise HTTPException(
        status_code=429,
        detail="Problem search limit reached.",
        headers={"Retry-After": str(max(1, ceil(retry_after_ms / 1000)))},
    )
