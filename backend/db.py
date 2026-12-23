import logging
from pathlib import Path

from pymongo import MongoClient
from pymongo.database import Database

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings

from backend.config import settings

logger = logging.getLogger(__name__)
# Chroma 1.0.12 emits telemetry errors even when telemetry is disabled.
logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

_mongo_client: MongoClient | None = None
_db: Database | None = None
_chroma: Chroma | None = None


async def connect_db() -> None:
    global _mongo_client, _db, _chroma

    try:
        _mongo_client = MongoClient(settings.MONGO_URI, serverSelectionTimeoutMS=5000)
        _db = _mongo_client[settings.MONGO_DB_NAME]
        _mongo_client.admin.command("ping")
        logger.info("MongoDB connected (db: %s)", settings.MONGO_DB_NAME)
    except Exception as exc:
        logger.error("MongoDB connection failed: %s", exc)
        raise

    try:
        chroma_path = settings.CHROMA_PATH
        if not (Path(chroma_path) / "chroma.sqlite3").is_file():
            raise RuntimeError(f"Chroma snapshot is missing at {chroma_path}")

        embeddings = OpenAIEmbeddings(
            model=settings.OPENAI_EMBEDDING_MODEL,
            openai_api_key=settings.OPENAI_API_KEY,
        )
        _chroma = Chroma(
            collection_name=settings.CHROMA_COLLECTION,
            embedding_function=embeddings,
            persist_directory=chroma_path,
            create_collection_if_not_exists=False,
        )

        try:
            count = _chroma._collection.count()
        except Exception:
            count = 0

        logger.info(
            "Chroma ready — path=%s  collection=%s  vectors=%d",
            chroma_path,
            settings.CHROMA_COLLECTION,
            count,
        )

        if settings.HYBRID_RETRIEVAL:
            try:
                from backend.rag.bm25_index import warm_bm25_index
                n_indexed = warm_bm25_index(_chroma)
                logger.info("BM25 sparse index ready — %d chunks", n_indexed)
            except RuntimeError as exc:
                logger.warning("BM25 warm-up skipped (rank_bm25 not installed?): %s", exc)
            except Exception as exc:
                logger.warning("BM25 warm-up failed (non-fatal): %s", exc)

    except Exception as exc:
        logger.warning("Chroma initialisation failed (non-fatal): %s", exc)
        _chroma = None


async def close_db() -> None:
    global _mongo_client, _db, _chroma
    if _mongo_client is not None:
        _mongo_client.close()
        logger.info("MongoDB connection closed")
    _mongo_client = None
    _db = None
    _chroma = None


def get_db() -> Database:
    if _db is None:
        raise RuntimeError("Database not initialised — connect_db() was never called")
    return _db


def get_chroma() -> Chroma:
    if _chroma is None:
        raise RuntimeError(
            "Chroma vector store is not available. "
            "The chroma_db directory may be empty or initialisation failed."
        )
    return _chroma
