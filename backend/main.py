import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from pymongo import timeout

from backend.config import settings
from backend.db import close_db, connect_db, get_chroma, get_db
from backend.routers import problems, hints, recommend, complexity, sessions, auth, users, chat

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Validate inference and authentication settings before starting the service.
    _ = settings.GEMINI_API_KEY, settings.JWT_SECRET
    try:
        await connect_db()
        yield
    finally:
        await close_db()


app = FastAPI(
    title="LeetBot API",
    description="RAG-based LeetCode assistant — hints, complexity analysis, recommendations",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def _global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


app.include_router(problems.router,   prefix="/problems",   tags=["problems"])
app.include_router(hints.router,      prefix="/hints",      tags=["hints"])
app.include_router(recommend.router,  prefix="/recommend",  tags=["recommend"])
app.include_router(complexity.router, prefix="/complexity", tags=["complexity"])
app.include_router(sessions.router,   prefix="/sessions",   tags=["sessions"])
app.include_router(auth.router,       prefix="/auth",       tags=["auth"])
app.include_router(users.router,      prefix="/users",      tags=["users"])
app.include_router(chat.router,       tags=["chat"])


@app.get("/", tags=["health"])
def root():
    return {"status": "ok", "message": "LeetBot API is running"}


@app.get("/health", tags=["health"])
def health_check():
    health = {
        "status": "ok",
        "mongodb": "unknown",
        "vector_store": "unknown",
    }

    try:
        db = get_db()
        with timeout(2):
            problem = db[settings.MONGO_PROBLEMS_COLLECTION].find_one({}, {"_id": 1})
        if problem is None:
            health["mongodb"] = "problems collection empty"
            health["status"] = "degraded"
        else:
            health["mongodb"] = "connected"
    except Exception as exc:
        logger.warning("Health-check MongoDB error: %s", exc)
        health["mongodb"] = "unavailable"
        health["status"] = "degraded"

    try:
        chroma = get_chroma()
        count = chroma._collection.count()
        if count:
            from backend.rag import bm25_index
            health["reranker"] = settings.RERANKER_BACKEND
            if bm25_index.statement_index is not None:
                health["vector_store"] = f"available ({len(bm25_index.statement_index.docs)} LSA vectors)"
                health["retrieval"] = "hybrid"
            elif chroma.embeddings is None:
                health["vector_store"] = f"available ({count} documents)"
                health["retrieval"] = "keyword"
            else:
                health["vector_store"] = f"available ({count} vectors)"
                health["retrieval"] = "hybrid" if settings.HYBRID_RETRIEVAL else "dense"
        else:
            health["vector_store"] = "empty"
            health["status"] = "degraded"
        health["query_transform"] = settings.QUERY_TRANSFORM and health.get("retrieval") == "hybrid"
    except RuntimeError:
        health["vector_store"] = "unavailable"
        health["status"] = "degraded"
    except Exception as exc:
        logger.warning("Health-check Chroma error: %s", exc)
        health["vector_store"] = "unavailable"
        health["status"] = "degraded"

    return JSONResponse(
        status_code=200 if health["status"] == "ok" else 503,
        content=health,
    )


logger.info("Allowed CORS origins: %s", settings.CORS_ORIGINS)

app = CORSMiddleware(
    app=app,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)
