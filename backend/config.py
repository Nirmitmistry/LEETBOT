import os
from dotenv import load_dotenv

load_dotenv()


def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise RuntimeError(
            f"Required environment variable '{key}' is not set. "
            "Check your .env file or deployment environment."
        )
    return value


class _Settings:
    @property
    def MONGO_URI(self) -> str:
        return _require("MONGO_URI")

    @property
    def MONGO_DB_NAME(self) -> str:
        return os.getenv("MONGO_DB_NAME", "leetbot_db")

    @property
    def MONGO_PROBLEMS_COLLECTION(self) -> str:
        return os.getenv("MONGO_PROBLEMS_COLLECTION", "problems")

    @property
    def CHROMA_PATH(self) -> str:
        return os.getenv("CHROMA_PATH", "./chroma_db")

    @property
    def CHROMA_COLLECTION(self) -> str:
        return os.getenv("CHROMA_COLLECTION", "leetcode_chunks")

    @property
    def GEMINI_API_KEY(self) -> str:
        return _require("GEMINI_API_KEY")

    @property
    def GEMINI_MODEL_NAME(self) -> str:
        return os.getenv("GEMINI_MODEL_NAME", "gemini-3.6-flash")

    @property
    def GEMINI_EMBEDDING_MODEL(self) -> str:
        return os.getenv("GEMINI_EMBEDDING_MODEL", "models/gemini-embedding-001")

    @property
    def GEMINI_EMBEDDING_DIMENSIONS(self) -> int:
        return int(os.getenv("GEMINI_EMBEDDING_DIMENSIONS", "768"))

    @property
    def JWT_SECRET(self) -> str:
        return _require("JWT_SECRET")

    @property
    def JWT_ALGORITHM(self) -> str:
        return os.getenv("JWT_ALGORITHM", "HS256")

    @property
    def JWT_EXPIRE_MINUTES(self) -> int:
        return int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))

    @property
    def CORS_ORIGINS(self) -> list[str]:
        raw = os.getenv("CORS_ORIGINS", "http://localhost:5173")
        # Browser Origin headers never include a trailing slash.
        return [origin for item in raw.split(",") if (origin := item.strip().rstrip("/"))]

    @property
    def LEETCODE_SESSION(self) -> str:
        return os.getenv("LEETCODE_SESSION", "")

    @property
    def SCRAPE_DELAY(self) -> float:
        return float(os.getenv("SCRAPE_DELAY", "1.5"))

    @property
    def INGESTION_BATCH_SIZE(self) -> int:
        return int(os.getenv("INGESTION_BATCH_SIZE", "10"))

    @property
    def RERANKER_BACKEND(self) -> str:
        value = os.getenv("RERANKER_BACKEND", "local").lower()
        if value not in ("local", "cohere", "lexical", "disabled"):
            raise RuntimeError(
                f"RERANKER_BACKEND must be 'local', 'cohere', 'lexical', or 'disabled', got '{value}'"
            )
        return value

    @property
    def RERANKER_CANDIDATE_K(self) -> int:
        return int(os.getenv("RERANKER_CANDIDATE_K", "25"))

    @property
    def RERANKER_TOP_N(self) -> int:
        return int(os.getenv("RERANKER_TOP_N", "4"))

    @property
    def RERANKER_THRESHOLD(self) -> float:
        return float(os.getenv("RERANKER_THRESHOLD", "-5.0"))

    @property
    def RERANKER_LOCAL_MODEL(self) -> str:
        return os.getenv("RERANKER_LOCAL_MODEL", "BAAI/bge-reranker-large")

    @property
    def COHERE_API_KEY(self) -> str:
        return os.getenv("COHERE_API_KEY", "")

    @property
    def HYBRID_RETRIEVAL(self) -> bool:
        return os.getenv("HYBRID_RETRIEVAL", "true").lower() in ("1", "true", "yes")

    @property
    def QUERY_TRANSFORM(self) -> bool:
        return os.getenv("QUERY_TRANSFORM", "true").lower() in ("1", "true", "yes")

    @property
    def HYBRID_CANDIDATE_K(self) -> int:
        return int(os.getenv("HYBRID_CANDIDATE_K", "30"))

    @property
    def REDIS_URL(self) -> str:
        return os.getenv("REDIS_URL", "").strip()

    @property
    def SEMANTIC_CACHE_THRESHOLD(self) -> float:
        return float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.92"))

    @property
    def SEMANTIC_CACHE_TTL_S(self) -> int:
        return int(os.getenv("SEMANTIC_CACHE_TTL_S", "604800"))


settings = _Settings()
