"""Receipt file validation and Supabase Storage / local dev storage."""

from __future__ import annotations

from uuid import UUID

import httpx
from fastapi import HTTPException, status

from backend.app.config import Settings, get_settings

MAX_RECEIPT_BYTES = 10 * 1024 * 1024  # 10 MB

_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_PDF_MAGIC = b"%PDF-"


def detect_mime_from_bytes(data: bytes) -> str:
    """Validate file type strictly by content magic bytes (never trust filename/extension)."""
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That file is empty. Please choose a photo or PDF of your receipt.",
        )
    if len(data) > MAX_RECEIPT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="That file is larger than 10 MB. Please upload a smaller photo or PDF.",
        )
    if data.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    if data.startswith(_PNG_MAGIC):
        return "image/png"
    if data.startswith(_PDF_MAGIC):
        return "application/pdf"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Please upload a JPG, PNG, or PDF receipt.",
    )


class ReceiptStorage:
    """Handles storing and deleting receipt images in Supabase Storage or memory."""

    def __init__(self) -> None:
        self._memory_objects: dict[str, tuple[bytes, str]] = {}

    async def upload(
        self,
        user_id: UUID,
        receipt_id: UUID,
        data: bytes,
        mime_type: str,
        settings: Settings | None = None,
    ) -> str:
        cfg = settings or get_settings()
        ext = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}[mime_type]
        path = f"{user_id}/{receipt_id}.{ext}"

        if cfg.is_supabase_configured and cfg.supabase_service_role_key:
            url = f"{cfg.supabase_url}/storage/v1/object/{cfg.supabase_storage_bucket}/{path}"
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {cfg.supabase_service_role_key}",
                        "apikey": cfg.supabase_service_role_key,
                        "Content-Type": mime_type,
                        "x-upsert": "true",
                    },
                    content=data,
                )
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="We couldn't save your receipt right now. Please try again.",
                )
            return path

        self._memory_objects[path] = (data, mime_type)
        return path

    async def delete(self, path: str, settings: Settings | None = None) -> None:
        cfg = settings or get_settings()
        self._memory_objects.pop(path, None)
        if cfg.is_supabase_configured and cfg.supabase_service_role_key:
            url = f"{cfg.supabase_url}/storage/v1/object/{cfg.supabase_storage_bucket}/{path}"
            async with httpx.AsyncClient(timeout=15.0) as client:
                await client.delete(
                    url,
                    headers={
                        "Authorization": f"Bearer {cfg.supabase_service_role_key}",
                        "apikey": cfg.supabase_service_role_key,
                    },
                )

    def get_memory_object(self, path: str) -> tuple[bytes, str] | None:
        return self._memory_objects.get(path)


receipt_storage = ReceiptStorage()
