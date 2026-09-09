
from langchain_openai import OpenAIEmbeddings
from backend.config import settings


def get_embedder() -> OpenAIEmbeddings:
    """
    Return the embedding model used for ingestion.

    IMPORTANT: This MUST match the embedding model configured in
    backend/db.py (OpenAIEmbeddings with OPENAI_EMBEDDING_MODEL).
    Using a different model here than in the backend causes a dimension
    mismatch and breaks all similarity searches at query time.

    Current model : text-embedding-3-small  (1 536 dims, ~$0.02 / 1M tokens)
    """
    return OpenAIEmbeddings(
        model=settings.OPENAI_EMBEDDING_MODEL,
        openai_api_key=settings.OPENAI_API_KEY,
    )
