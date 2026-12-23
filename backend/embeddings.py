from collections.abc import Mapping

from langchain_google_genai import GoogleGenerativeAIEmbeddings

from backend.config import settings


def get_embedder(*, task_type: str | None = None) -> GoogleGenerativeAIEmbeddings:
    return GoogleGenerativeAIEmbeddings(
        model=settings.GEMINI_EMBEDDING_MODEL,
        google_api_key=settings.GEMINI_API_KEY,
        output_dimensionality=settings.GEMINI_EMBEDDING_DIMENSIONS,
        task_type=task_type,
        vertexai=False,
        request_options={"timeout": 60},
    )


def embedding_metadata() -> dict[str, str | int]:
    return {
        "embedding_model": settings.GEMINI_EMBEDDING_MODEL.removeprefix("models/"),
        "embedding_dimensions": settings.GEMINI_EMBEDDING_DIMENSIONS,
    }


def validate_embedding_metadata(
    metadata: Mapping | None, *, allow_incomplete: bool = False
) -> None:
    expected = embedding_metadata()
    if metadata is None or any(metadata.get(key) != value for key, value in expected.items()):
        raise RuntimeError(
            f"Chroma index does not match {expected['embedding_model']} "
            f"({expected['embedding_dimensions']} dimensions). "
            "Rebuild it with scripts/rebuild_chroma.py before using it."
        )
    if metadata.get("embedding_migration_pending") and not allow_incomplete:
        raise RuntimeError("The Gemini Chroma migration is incomplete. Resume scripts/migrate_chroma.py.")


def has_gemini_embeddings(metadata: Mapping | None) -> bool:
    """Recognize a Gemini index or an older, unlabelled snapshot."""
    if not metadata or not embedding_metadata().keys() & metadata.keys():
        return False
    validate_embedding_metadata(metadata)
    return True
