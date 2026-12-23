"""Re-embed the existing Chroma documents into a separate Gemini index."""

import argparse
from pathlib import Path
import time

import chromadb
from chromadb.config import Settings
from google.genai.errors import APIError
from langchain_core.documents import Document

from backend.config import settings
from backend.embeddings import get_embedder
from ingestion.indexer import get_vectorstore


def migrate(source_path: Path, batch_size: int) -> None:
    destination = Path(settings.CHROMA_PATH)
    if source_path.resolve() == destination.resolve():
        raise ValueError("Set CHROMA_PATH to a different directory for the Gemini index.")
    if not (source_path / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"Chroma source is missing at {source_path}")

    source_client = chromadb.PersistentClient(
        str(source_path), settings=Settings(anonymized_telemetry=False)
    )
    source = source_client.get_collection(settings.CHROMA_COLLECTION)
    total = source.count()
    if not total:
        raise RuntimeError(f"Chroma source is empty at {source_path}")

    target = get_vectorstore(get_embedder(), migrating=True)
    completed = set(target.get(include=[])["ids"])
    source_ids = set(source.get(include=[])["ids"])
    if completed - source_ids:
        raise RuntimeError("The destination contains IDs outside the source snapshot.")

    remaining = sorted(source_ids - completed)
    metadata = dict(target._collection.metadata or {})
    # Chroma stores the distance metric in its collection configuration.
    metadata.pop("hnsw:space", None)
    if remaining and not metadata.get("embedding_migration_pending"):
        target._collection.modify(metadata={**metadata, "embedding_migration_pending": True})
    print(f"Migrating {total:,} Chroma documents ({len(completed):,} already migrated)", flush=True)
    for offset in range(0, len(remaining), batch_size):
        page = source.get(
            ids=remaining[offset:offset + batch_size], include=["documents", "metadatas"]
        )
        documents = [
            Document(page_content=text, metadata=metadata or {})
            for text, metadata in zip(page["documents"], page["metadatas"], strict=True)
        ]
        for attempt in range(3):
            try:
                target.add_documents(documents, ids=page["ids"])
                break
            except Exception as exc:
                cause = exc.__cause__ or exc
                if not isinstance(cause, APIError) or cause.code not in (429, 500, 503) or attempt == 2:
                    raise
                delay = 30 * (attempt + 1)
                print(f"Gemini returned HTTP {cause.code}; retrying in {delay}s", flush=True)
                time.sleep(delay)
        count = len(completed) + offset + len(documents)
        if offset % (batch_size * 10) == 0 or count == total:
            print(f"Embedded {count:,}/{total:,} documents", flush=True)

    if set(target.get(include=[])["ids"]) != source_ids:
        raise RuntimeError("The destination document IDs do not match the source.")
    metadata.pop("embedding_migration_pending", None)
    target._collection.modify(metadata=metadata)
    print(f"Gemini index is complete at {destination}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("chroma_db"))
    parser.add_argument("--batch-size", type=int, choices=range(1, 101), default=100,
                        metavar="1-100")
    args = parser.parse_args()
    migrate(args.source, args.batch_size)
