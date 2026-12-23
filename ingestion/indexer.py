"""
indexer.py — Chroma vector-store helpers for LEETBOT ingestion.

upsert_documents() replaces vectors whose doc_id matches. Re-ingestion can
update existing chunks without creating duplicates.
"""

from dotenv import load_dotenv
import logging
import chromadb
import chromadb.config
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from langchain_core.documents import Document

load_dotenv()

# chromadb 1.0.x has a broken telemetry client (capture() signature mismatch).
# Suppress the resulting error logs — they are cosmetic and don't affect behaviour.
logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

from backend.config import settings  # noqa: E402
from backend.embeddings import embedding_metadata, validate_embedding_metadata  # noqa: E402


def get_vectorstore(embedder: Embeddings, *, migrating: bool = False) -> Chroma:
    _settings = chromadb.config.Settings(
        is_persistent=True,
        persist_directory=settings.CHROMA_PATH,
        anonymized_telemetry=False,
    )
    chroma_client = chromadb.Client(_settings)
    metadata = {"hnsw:space": "cosine", **embedding_metadata()}
    if migrating:
        metadata["embedding_migration_pending"] = True
    vectorstore = Chroma(
        client=chroma_client,
        collection_name=settings.CHROMA_COLLECTION,
        embedding_function=embedder,
        collection_metadata=metadata,
    )
    validate_embedding_metadata(vectorstore._collection.metadata, allow_incomplete=migrating)
    return vectorstore


def upsert_documents(vectorstore: Chroma, documents: list[Document]) -> None:
    """Upsert by doc_id after embedding completes."""
    vectorstore.add_documents(
        documents=documents, ids=[doc.metadata["doc_id"] for doc in documents]
    )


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
