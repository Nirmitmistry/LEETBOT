"""
run.py — Batch ingestion runner for LEETBOT.

Usage
-----
Normal run (skip already-indexed problems):
    python -m ingestion.run

Re-ingest / re-chunk everything (upserts in place, no duplicates):
    python -m ingestion.run --reingest

Re-ingest only specific problems by their integer ID:
    python -m ingestion.run --reingest --ids 1 2 42

How --reingest works
--------------------
- Skips the "already indexed?" check so every problem goes through the
  chunker again.
- upsert_documents() deletes old vectors by doc_id before inserting new
  ones, so there are zero duplicate vectors in Chroma after re-ingestion.
- Safe to interrupt and restart: already-updated problems just get
  upserted again (idempotent).
"""

import argparse
import time
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

from backend.config import settings  # noqa: E402
from ingestion.chunker import chunk_problem
from ingestion.embedder import get_embedder
from ingestion.indexer import get_vectorstore, upsert_documents, collection_stats

# ---------------------------------------------------------------------------
# OpenAI text-embedding-3-small has no daily quota.
# Rate limit: 1,000,000 tokens/min — effectively unlimited for this dataset.
# INGESTION_BATCH_DELAY_S defaults to 0; set to a non-zero value only if you
# hit 429s on a low-tier OpenAI plan.
# ---------------------------------------------------------------------------
_BATCH_DELAY_S: float = float(
    __import__("os").getenv("INGESTION_BATCH_DELAY_S", "0")
)  # seconds to sleep between Chroma upsert batches (0 = no delay for OpenAI)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LEETBOT ingestion pipeline")
    parser.add_argument(
        "--reingest",
        action="store_true",
        default=False,
        help=(
            "Re-chunk and re-index all problems (or only --ids if specified). "
            "Old vectors are deleted and replaced; no duplicates are created."
        ),
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        type=int,
        metavar="ID",
        default=None,
        help="Only process problems with these integer _id values (implies --reingest).",
    )
    return parser.parse_args()


def run(reingest: bool = False, problem_ids: list[int] | None = None) -> None:
    """
    Main ingestion entry point.

    Parameters
    ----------
    reingest     : If True, skip the already-indexed check and upsert everything.
    problem_ids  : Optional list of specific problem _id values to process.
                   When provided, only those problems are fetched from Mongo.
                   Implies reingest=True.
    """
    if problem_ids:
        reingest = True  # specific-ID runs always re-ingest

    mode_label = "RE-INGEST" if reingest else "normal"
    if problem_ids:
        mode_label += f" (ids={problem_ids})"

    print(f"\nConnecting to MongoDB…  [mode: {mode_label}]")
    client = MongoClient(settings.MONGO_URI)
    mongo_collection = client[settings.MONGO_DB_NAME][settings.MONGO_PROBLEMS_COLLECTION]

    # Build Mongo query
    mongo_query: dict = {}
    if problem_ids:
        mongo_query = {"_id": {"$in": problem_ids}}

    total = mongo_collection.count_documents(mongo_query)
    print(f"      Found {total:,} problems in MongoDB "
          f"({settings.MONGO_DB_NAME}.{settings.MONGO_PROBLEMS_COLLECTION})")

    print("\n Setting up embedder + Chroma vectorstore…")
    embedder = get_embedder()
    vectorstore = get_vectorstore(embedder)
    collection_stats(vectorstore)

    # Build the set of already-indexed problem_ids (only needed in normal mode).
    # Use paginated fetches (PAGE_SIZE vectors at a time) to avoid loading the
    # entire Chroma metadata into RAM in one shot — on a large collection this
    # causes a multi-minute hang.
    existing_problem_ids: set[str] = set()
    if not reingest:
        try:
            _PAGE_SIZE = 500
            _total_vecs = vectorstore._collection.count()
            print(f"      Scanning {_total_vecs:,} existing vectors for indexed problem IDs…")
            _offset = 0
            while _offset < _total_vecs:
                _page = vectorstore._collection.get(
                    limit=_PAGE_SIZE, offset=_offset, include=["metadatas"]
                )
                for _m in _page.get("metadatas", []):
                    if _m and "problem_id" in _m:
                        existing_problem_ids.add(_m["problem_id"])
                _offset += _PAGE_SIZE
            if existing_problem_ids:
                print(
                    f"      Found {len(existing_problem_ids):,} already-indexed problem IDs "
                    "— will skip them\n"
                )
        except Exception:
            pass

    print(f"\n Starting ingestion in batches of {settings.INGESTION_BATCH_SIZE} problems…")

    processed = 0
    skipped = 0
    start_time = time.time()

    # -----------------------------------------------------------------------
    # Cursor strategy: materialise ALL _id values into a plain Python list
    # up front using a short-lived cursor (no no_cursor_timeout — Atlas
    # shared tiers disallow it).  After that, every per-batch fetch is a
    # brand-new, short-lived query that completes in milliseconds — no
    # cursor is ever open during the 65-second rate-limit sleeps.
    # -----------------------------------------------------------------------
    id_cursor = mongo_collection.find(
        mongo_query, {"_id": 1}
    )
    try:
        all_ids: list = [doc["_id"] for doc in id_cursor]
    finally:
        id_cursor.close()

    # Filter out already-indexed problems before building batches
    if not reingest and existing_problem_ids:
        all_ids = [oid for oid in all_ids if str(oid) not in existing_problem_ids]
        skipped = total - len(all_ids)

    # Slice into fixed-size batches and fetch each one fresh from MongoDB.
    # Each find() here opens and fully drains in one shot — no long-lived cursor.
    batch_size = settings.INGESTION_BATCH_SIZE
    for batch_start in range(0, len(all_ids), batch_size):
        batch_ids = all_ids[batch_start: batch_start + batch_size]

        batch_docs  = list(mongo_collection.find({"_id": {"$in": batch_ids}}))
        batch_slugs = [doc.get("slug", str(doc["_id"])) for doc in batch_docs]

        _process_batch(batch_docs, batch_slugs, vectorstore, processed, total)
        processed += len(batch_docs)

    elapsed = time.time() - start_time
    print(f"\n Ingestion complete in {elapsed:.1f}s")
    print(f"      Processed : {processed:,} problems")
    print(f"      Skipped   : {skipped:,} (already indexed, skipped in normal mode)")
    collection_stats(vectorstore)


def _process_batch(
    batch_docs:  list[dict],
    batch_slugs: list[str],
    vectorstore,
    processed:   int,
    total:       int,
) -> None:
    all_chunks = []

    for problem, slug in zip(batch_docs, batch_slugs):
        try:
            chunks = chunk_problem(problem)
            all_chunks.extend(chunks)
        except Exception as e:
            print(f"  [chunk error] #{problem.get('_id')} {slug}: {e}")
            continue

    if not all_chunks:
        return

    import re as _re
    _MAX_RETRIES = 3
    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            upsert_documents(vectorstore, all_chunks)
            end = min(processed + len(batch_docs), total)
            print(
                f"  Indexed problems {processed + 1}–{end}/{total} "
                f"({len(all_chunks)} chunks upserted)"
            )
            # Rate-limit guard: pause so we don't exceed Gemini free-tier quota
            # (100 embedContent requests/min). Skip delay after the final batch.
            if end < total and _BATCH_DELAY_S > 0:
                print(f"  [rate limit] sleeping {_BATCH_DELAY_S:.0f}s …")
                time.sleep(_BATCH_DELAY_S)
            break  # success — exit retry loop
        except Exception as e:
            err_str = str(e)
            _m = _re.search(r"'retryDelay':\s*'(\d+)s'", err_str)
            is_quota = "RESOURCE_EXHAUSTED" in err_str or "429" in err_str
            if is_quota and attempt < _MAX_RETRIES:
                wait_s = int(_m.group(1)) + 5 if _m else 65
                print(
                    f"  [quota 429] batch at {processed + 1} — "
                    f"waiting {wait_s}s then retrying "
                    f"(attempt {attempt}/{_MAX_RETRIES})…"
                )
                time.sleep(wait_s)
            else:
                print(f"  [upsert error] batch starting at {processed + 1}: {e}")


if __name__ == "__main__":
    args = _parse_args()
    run(reingest=args.reingest, problem_ids=args.ids)
