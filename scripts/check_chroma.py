"""Materialize Git LFS pointers on Render and smoke-test the bundled index."""

import hashlib
import logging
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import chromadb
from chromadb.config import Settings
import requests

from backend.config import settings
from backend.embeddings import has_gemini_embeddings


LFS_POINTER = re.compile(
    rb"version https://git-lfs.github.com/spec/v1\r?\n"
    rb"oid sha256:([0-9a-f]{64})\r?\nsize ([0-9]+)\r?\n?"
)


def materialize_lfs_file(path: Path) -> None:
    if path.stat().st_size > 1024:
        return
    pointer = LFS_POINTER.fullmatch(path.read_bytes())
    if pointer is None:
        return

    slug = os.getenv("RENDER_GIT_REPO_SLUG")
    commit = os.getenv("RENDER_GIT_COMMIT")
    if not slug or not commit:
        raise RuntimeError(f"{path} is a Git LFS pointer. Run git lfs pull.")

    expected_hash, expected_size = pointer.groups()
    expected_size = int(expected_size)
    url = f"https://media.githubusercontent.com/media/{quote(slug)}/{quote(commit)}/{quote(path.as_posix())}"
    digest = hashlib.sha256()
    print(f"Downloading {path} from GitHub LFS", flush=True)
    temp_path = None
    try:
        with requests.get(url, stream=True, timeout=(10, 60)) as response:
            response.raise_for_status()
            with NamedTemporaryFile(dir=path.parent, delete=False) as output:
                temp_path = Path(output.name)
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
                    if output.tell() > expected_size:
                        raise RuntimeError(f"Unexpected size for Git LFS object {path}")
                if output.tell() != expected_size or digest.hexdigest() != expected_hash.decode():
                    raise RuntimeError(f"Git LFS object {path} failed integrity verification")
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> None:
    logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)
    path = Path(settings.CHROMA_PATH)
    if not (path / "chroma.sqlite3").is_file():
        raise RuntimeError(f"Chroma snapshot is missing at {path}")
    client = chromadb.PersistentClient(str(path), settings=Settings(anonymized_telemetry=False))
    collection = client.get_collection(settings.CHROMA_COLLECTION)
    if not has_gemini_embeddings(collection.metadata):
        sample = collection.get(limit=1, include=["documents"])
        if not sample["documents"] or not sample["documents"][0]:
            raise RuntimeError(f"Chroma collection {collection.name} has no searchable documents")
        if settings.HYBRID_RETRIEVAL:
            from backend.rag.lsa import build_index
            build_index(collection, path / "statements.npz")
        return

    for binary in path.glob("*/*.bin"):
        materialize_lfs_file(binary)
    sample = collection.get(limit=1, include=["embeddings"])
    if not sample["ids"]:
        raise RuntimeError(f"Chroma collection {collection.name} is empty")
    vector = sample["embeddings"][0]
    if len(vector) != settings.GEMINI_EMBEDDING_DIMENSIONS:
        raise RuntimeError("Chroma index vector dimensions do not match the Gemini configuration")
    result = collection.query(query_embeddings=[vector], n_results=1, include=[])
    if not result["ids"][0]:
        raise RuntimeError(f"Chroma collection {collection.name} returned no results")
    print(f"Chroma index ready with {collection.count():,} vectors")


if __name__ == "__main__":
    main()
