"""Receipt upload and status endpoints."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status

from backend.app.auth import get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import ReceiptOut, UserContext
from backend.app.rate_limit import rate_limiter
from backend.app.services.extraction import (
    GeminiCaller,
    build_draft_from_extraction,
    extract_receipt_with_retry,
)
from backend.app.storage import detect_mime_from_bytes, receipt_storage

logger = logging.getLogger(__name__)

router = APIRouter(tags=["receipts"])

# Optional override hook for testing without monkeypatching internals
_gemini_caller_override: GeminiCaller | None = None


def set_gemini_caller_for_tests(caller: GeminiCaller | None) -> None:
    global _gemini_caller_override
    _gemini_caller_override = caller


@router.post("/api/receipts", response_model=ReceiptOut, status_code=status.HTTP_201_CREATED)
async def upload_receipt(
    file: UploadFile = File(...),
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ReceiptOut:
    """Upload a receipt photo or PDF, extract fields, and return draft or failed status."""
    rate_limiter.check_and_record(
        user.user_id, "upload", limit=settings.rate_limit_uploads_per_hour
    )

    data = await file.read()
    mime_type = detect_mime_from_bytes(data)

    db = get_db(settings)
    profile = db.ensure_profile_and_defaults(user.user_id, user.email)

    receipt = db.create_receipt(user.user_id, storage_path=None, status="processing")
    storage_path = await receipt_storage.upload(
        user.user_id, receipt.id, data, mime_type, settings=settings
    )
    db.update_receipt(user.user_id, receipt.id, status="processing", storage_path=storage_path)

    try:
        extraction = await extract_receipt_with_retry(
            data, mime_type, settings, gemini_caller=_gemini_caller_override
        )
        image_url = f"/api/receipts/{receipt.id}/image" if profile.keep_receipt_image else None
        draft = build_draft_from_extraction(
            extraction, user.user_id, db, image_url=image_url
        )
        updated = db.update_receipt(
            user.user_id,
            receipt.id,
            status="ready",
            draft=draft,
            storage_path=storage_path if profile.keep_receipt_image else None,
        )
        if not profile.keep_receipt_image:
            await receipt_storage.delete(storage_path, settings=settings)
        return updated  # type: ignore[return-value]
    except Exception:
        logger.info("Receipt extraction failed for receipt %s", receipt.id)
        if not profile.keep_receipt_image:
            await receipt_storage.delete(storage_path, settings=settings)
        updated = db.update_receipt(
            user.user_id,
            receipt.id,
            status="failed",
            error_message=(
                "We couldn't read this photo. Try again with better light, "
                "or type the details in yourself."
            ),
            storage_path=storage_path if profile.keep_receipt_image else None,
        )
        return updated  # type: ignore[return-value]


@router.get("/api/receipts/{receipt_id}", response_model=ReceiptOut)
async def get_receipt(
    receipt_id: UUID,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ReceiptOut:
    """Fetch receipt processing status and extracted draft."""
    db = get_db(settings)
    receipt = db.get_receipt(user.user_id, receipt_id)
    if not receipt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt not found.")
    return receipt


@router.get("/api/receipts/{receipt_id}/image")
async def get_receipt_image(
    receipt_id: UUID,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Serve stored receipt image if kept by user preference."""
    db = get_db(settings)
    storage_path = db.get_receipt_storage_path(user.user_id, receipt_id)
    if not storage_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt image not found.")
    obj = receipt_storage.get_memory_object(storage_path)
    if not obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt image not found.")
    data, mime_type = obj
    return Response(content=data, media_type=mime_type)
