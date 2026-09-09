"""
indexer.py — Chroma vector-store helpers for LEETBOT ingestion.

upsert_documents() is a true upsert: it deletes any existing vectors whose
doc_id matches before inserting the new ones.  This allows re-ingestion
(re-chunking) to update stale vectors without creating duplicates.
"""

from dotenv import load_dotenv
import logging
import chromadb
import chromadb.config
from langchain_chroma import Chroma
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_core.documents import Document

load_dotenv()

# chromadb 1.0.x has a broken telemetry client (capture() signature mismatch).
# Suppress the resulting error logs — they are cosmetic and don't affect behaviour.
logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

from backend.config import settings  # noqa: E402


def get_vectorstore(embedder: GoogleGenerativeAIEmbeddings) -> Chroma:
    _settings = chromadb.config.Settings(
        is_persistent=True,
        persist_directory=settings.CHROMA_PATH,
        anonymized_telemetry=False,
    )
    chroma_client = chromadb.Client(_settings)
    return Chroma(
        client=chroma_client,
        collection_name=settings.CHROMA_COLLECTION,
        embedding_function=embedder,
        collection_metadata={"hnsw:space": "cosine"},
    )


def upsert_documents(vectorstore: Chroma, documents: list[Document]) -> None:
    """
    Upsert documents by doc_id.

    Strategy: delete any existing vectors with the same IDs first, then add.
    This guarantees that re-ingestion updates chunk text/metadata without
    leaving stale or duplicate vectors behind.
    """
    ids = [doc.metadata["doc_id"] for doc in documents]

    # Delete existing vectors for these IDs (no-op if they don't exist)
    try:
        vectorstore._collection.delete(ids=ids)
    except Exception:
        # Collection may be empty or IDs may not exist — safe to ignore
        pass

    vectorstore.add_documents(documents=documents, ids=ids)


def get_existing_problem_ids(vectorstore: Chroma) -> set[str]:
    """
    Return the set of problem_ids already indexed in Chroma.
    Uses paginated fetches (500 per page) to avoid loading the entire
    collection metadata into RAM in one shot — which hangs on large DBs.
    """
    try:
        _PAGE_SIZE = 500
        total = vectorstore._collection.count()
        pids: set[str] = set()
        offset = 0
        while offset < total:
            page = vectorstore._collection.get(
                limit=_PAGE_SIZE, offset=offset, include=["metadatas"]
            )
            for m in page.get("metadatas", []):
                if m and "problem_id" in m:
                    pids.add(m["problem_id"])
            offset += _PAGE_SIZE
        return pids
    except Exception:
        return set()


def get_existing_doc_ids(vectorstore: Chroma) -> set[str]:
    """Return the raw set of doc_ids (vector IDs) stored in Chroma."""
    try:
        result = vectorstore._collection.get(include=[])
        return set(result.get("ids", []))
    except Exception:
        return set()


def collection_stats(vectorstore: Chroma) -> None:
    count = vectorstore._collection.count()
    print(f"Chroma '{settings.CHROMA_COLLECTION}': {count:,} vectors stored")
