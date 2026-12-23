import logging
from pathlib import Path

import chromadb
from pymongo import MongoClient
from pymongo.database import Database

from langchain_chroma import Chroma
from backend.config import settings
from backend.embeddings import get_embedder, has_gemini_embeddings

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

        client = chromadb.PersistentClient(
            path=chroma_path, settings=chromadb.Settings(anonymized_telemetry=False)
        )
        collection = client.get_collection(settings.CHROMA_COLLECTION)
        dense_ready = has_gemini_embeddings(collection.metadata)
        chroma = Chroma(
            client=client,
            collection_name=settings.CHROMA_COLLECTION,
            embedding_function=get_embedder() if dense_ready else None,
            create_collection_if_not_exists=False,
        )
        count = collection.count()

        logger.info(
            "Chroma ready — path=%s  collection=%s  documents=%d",
            chroma_path,
            settings.CHROMA_COLLECTION,
            count,
        )

        if settings.HYBRID_RETRIEVAL or not dense_ready:
            n_indexed = 0
            try:
                from backend.rag.bm25_index import warm_bm25_index
                n_indexed = warm_bm25_index(chroma)
                logger.info("BM25 sparse index ready — %d chunks", n_indexed)
            except RuntimeError as exc:
                logger.warning("BM25 warm-up skipped (rank_bm25 not installed?): %s", exc)
            except Exception as exc:
                logger.warning("BM25 warm-up failed (non-fatal): %s", exc)
            if not dense_ready and not n_indexed:
                raise RuntimeError("Keyword retrieval could not load the existing Chroma documents")
        if not dense_ready and settings.HYBRID_RETRIEVAL:
            from backend.rag import bm25_index
            if bm25_index.statement_index is None:
                logger.warning("LSA index missing, using keyword retrieval")
        _chroma = chroma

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
