"""Receipt extraction service using Gemini Vision with strict Pydantic validation."""

from __future__ import annotations

import base64
import json
import logging
import re
from datetime import date
from typing import Awaitable, Callable
from uuid import UUID

import httpx
from pydantic import ValidationError

from backend.app.config import Settings, get_settings
from backend.app.db import InMemoryDatabase, PostgresDatabase
from backend.app.models import DEFAULT_CATEGORIES, ReceiptDraft, ReceiptExtraction

logger = logging.getLogger(__name__)

_EXTRACTION_PROMPT = """You are reading a photo or PDF of a receipt or bill.
Return ONLY valid JSON matching this exact schema (no markdown, no explanation):
{
  "vendor": "string (shop or merchant name)",
  "purchase_date": "YYYY-MM-DD or null if not visible",
  "currency": "3-letter ISO currency code, e.g. USD",
  "total_amount": 0.00,
  "category": "one of: Groceries, Dining, Transport, Utilities, Shopping, Health, Entertainment, Other",
  "items": [
    {"name": "string", "quantity": 1, "unit_price": 0.00, "line_total": 0.00}
  ],
  "low_confidence_fields": ["list any uncertain field names from: vendor, purchase_date, total_amount, category"]
}"""

GeminiCaller = Callable[[bytes, str, str, Settings], Awaitable[str]]


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return cleaned


async def default_gemini_vision_call(
    file_bytes: bytes,
    mime_type: str,
    prompt: str,
    settings: Settings,
) -> str:
    """Call Gemini Vision REST API with inline base64 image/PDF."""
    if not settings.gemini_api_key or settings.gemini_api_key.startswith("your-"):
        raise RuntimeError("Gemini API key is not configured.")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_vision_model}:generateContent"
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(file_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        logger.warning("Gemini vision request failed with status %s", resp.status_code)
        raise RuntimeError(f"Gemini API error ({resp.status_code})")

    body = resp.json()
    try:
        return body["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Unexpected Gemini response structure") from exc


def parse_and_validate_extraction(raw_text: str) -> ReceiptExtraction:
    """Parse raw model output as JSON and validate against ReceiptExtraction."""
    cleaned = _strip_json_fences(raw_text)
    data = json.loads(cleaned)
    return ReceiptExtraction.model_validate(data)


async def extract_receipt_with_retry(
    file_bytes: bytes,
    mime_type: str,
    settings: Settings,
    gemini_caller: GeminiCaller | None = None,
) -> ReceiptExtraction:
    """Call Gemini Vision and validate; retry once with validation error feedback."""
    caller = gemini_caller or default_gemini_vision_call
    first_raw = await caller(file_bytes, mime_type, _EXTRACTION_PROMPT, settings)
    try:
        return parse_and_validate_extraction(first_raw)
    except (json.JSONDecodeError, ValidationError, ValueError) as first_err:
        retry_prompt = (
            f"{_EXTRACTION_PROMPT}\n\n"
            f"Your previous JSON response was invalid. Fix this validation error and return ONLY valid JSON:\n"
            f"{first_err}"
        )
        second_raw = await caller(file_bytes, mime_type, retry_prompt, settings)
        return parse_and_validate_extraction(second_raw)


def build_draft_from_extraction(
    extraction: ReceiptExtraction,
    user_id: UUID,
    db: InMemoryDatabase | PostgresDatabase,
    upload_date: date | None = None,
    image_url: str | None = None,
) -> ReceiptDraft:
    """Convert validated extraction into a reviewable ReceiptDraft with date fallback & duplicate check."""
    today = upload_date or date.today()
    low_conf = list(extraction.low_confidence_fields)
    needs_review = len(low_conf) > 0

    if extraction.purchase_date is None:
        resolved_date = today
        needs_review = True
        if "purchase_date" not in low_conf:
            low_conf.append("purchase_date")
    else:
        resolved_date = extraction.purchase_date

    # Normalize category against user's categories (fallback to Other if unrecognized)
    user_cats = {c.name.lower(): c.name for c in db.list_categories(user_id)}
    if not user_cats:
        user_cats = {c.lower(): c for c in DEFAULT_CATEGORIES}
    resolved_category = user_cats.get(extraction.category.strip().lower(), "Other")

    is_duplicate = db.has_duplicate_expense(
        user_id=user_id,
        vendor=extraction.vendor,
        purchase_date=resolved_date,
        total_amount=extraction.total_amount,
    )

    return ReceiptDraft(
        vendor=extraction.vendor,
        purchase_date=resolved_date,
        currency=extraction.currency,
        total_amount=extraction.total_amount,
        category=resolved_category,
        items=extraction.items,
        low_confidence_fields=low_conf,
        needs_review=needs_review,
        is_duplicate=is_duplicate,
        image_url=image_url,
    )
