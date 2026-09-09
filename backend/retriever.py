"""
backend/retriever.py — Stable public facade over backend.rag.retriever.

Routers import retrieve_and_rerank from here; the full pipeline lives in
backend/rag/retriever.py (hybrid dense+sparse, MongoDB hydration, reranking).
"""

from __future__ import annotations

from backend.rag.retriever import retrieve_and_rerank  # noqa: F401

__all__ = ["retrieve_and_rerank"]
