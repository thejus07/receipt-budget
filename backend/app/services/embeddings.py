"""Gemini embedding service for fuzzy expense search."""

from __future__ import annotations

import logging
from typing import Awaitable, Callable

import httpx

from backend.app.config import Settings, get_settings
from backend.app.models import ExpenseCreate

logger = logging.getLogger(__name__)

EmbeddingCaller = Callable[[str, Settings], Awaitable[list[float] | None]]
_embedding_override: EmbeddingCaller | None = None


def set_embedding_caller_for_tests(caller: EmbeddingCaller | None) -> None:
    """Override embedding generator in unit/integration tests."""
    global _embedding_override
    _embedding_override = caller


def build_expense_embedding_text(data: ExpenseCreate) -> str:
    """Build concise, non-PII text representation for semantic search."""
    item_names = ", ".join(item.name for item in data.items[:10])
    parts = [data.vendor, data.category]
    if item_names:
        parts.append(item_names)
    return " | ".join(parts)


async def generate_embedding(text: str, settings: Settings | None = None) -> list[float] | None:
    """Generate a 768-dim embedding via Gemini Embeddings API, or None if unconfigured."""
    cfg = settings or get_settings()
    if _embedding_override is not None:
        return await _embedding_override(text, cfg)

    if not cfg.gemini_api_key or cfg.gemini_api_key.startswith("your-"):
        return None

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{cfg.gemini_embedding_model}:embedContent"
    )
    payload = {
        "model": f"models/{cfg.gemini_embedding_model}",
        "content": {"parts": [{"text": text}]},
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": cfg.gemini_api_key, "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code >= 400:
            logger.warning("Gemini embedding failed with status %s", resp.status_code)
            return None
        return resp.json()["embedding"]["values"]
    except Exception:
        logger.warning("Gemini embedding request failed")
        return None
