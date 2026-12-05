"""Milestone 2 tests: upload validation, rate limiting, Gemini retry, and 10-receipt accuracy."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app.config import Settings, get_settings
from backend.app.db import InMemoryDatabase
from backend.app.models import ExpenseCreate
from backend.app.rate_limit import rate_limiter
from backend.app.routers.receipts import set_gemini_caller_for_tests
from backend.app.storage import MAX_RECEIPT_BYTES, receipt_storage

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF_BYTES = b"%PDF-1.4\n" + b"0" * 64


def _signup_token(client: TestClient, email: str = "u1@example.com") -> tuple[str, UUID]:
    rate_limiter.reset()
    resp = client.post("/api/auth/signup", json={"email": email, "password": "password123"})
    data = resp.json()
    return data["access_token"], UUID(data["user_id"])


def test_file_validation_rejects_bad_magic_bytes_and_oversized(client: TestClient) -> None:
    token, _ = _signup_token(client)
    headers = {"Authorization": f"Bearer {token}"}

    # Spoofed extension (.jpg) with plain text bytes
    bad_type = client.post(
        "/api/receipts",
        headers=headers,
        files={"file": ("fake.jpg", b"not really a jpeg", "image/jpeg")},
    )
    assert bad_type.status_code == 400

    # Empty file
    empty_resp = client.post(
        "/api/receipts",
        headers=headers,
        files={"file": ("empty.jpg", b"", "image/jpeg")},
    )
    assert empty_resp.status_code == 400

    # Over 10 MB
    oversized = b"\xff\xd8\xff" + b"a" * (MAX_RECEIPT_BYTES + 1)
    too_big = client.post(
        "/api/receipts",
        headers=headers,
        files={"file": ("huge.jpg", oversized, "image/jpeg")},
    )
    assert too_big.status_code == 413


def test_upload_retry_once_and_missing_date_fallback(client: TestClient) -> None:
    token, _ = _signup_token(client, "retry@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    calls: list[str] = []

    async def flaky_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            # Missing required vendor & invalid total_amount
            return '{"purchase_date": null, "total_amount": "not-a-number"}'
        return json.dumps(
            {
                "vendor": "Corner Cafe",
                "purchase_date": None,
                "currency": "USD",
                "total_amount": 9.50,
                "category": "Dining",
                "items": [],
                "low_confidence_fields": [],
            }
        )

    set_gemini_caller_for_tests(flaky_gemini)
    try:
        resp = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("receipt.jpg", JPEG_BYTES, "image/jpeg")},
        )
    finally:
        set_gemini_caller_for_tests(None)

    assert resp.status_code == 201
    body = resp.json()
    assert len(calls) == 2
    assert "validation error" in calls[1].lower()
    assert body["status"] == "ready"
    assert body["draft"]["vendor"] == "Corner Cafe"
    assert body["draft"]["purchase_date"] == date.today().isoformat()
    assert body["draft"]["needs_review"] is True
    assert "purchase_date" in body["draft"]["low_confidence_fields"]

    # Image should be deleted by default after extraction
    get_img = client.get(f"/api/receipts/{body['id']}/image", headers=headers)
    assert get_img.status_code == 404


def test_upload_marks_failed_when_retry_also_fails(client: TestClient) -> None:
    token, _ = _signup_token(client, "fail@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    async def always_bad_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        return "not json at all"

    set_gemini_caller_for_tests(always_bad_gemini)
    try:
        resp = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("blurry.png", PNG_BYTES, "image/png")},
        )
    finally:
        set_gemini_caller_for_tests(None)

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "failed"
    assert body["draft"] is None
    assert "better light" in body["error_message"]


def test_duplicate_warning_and_keep_image_preference(
    client: TestClient, db: InMemoryDatabase
) -> None:
    token, user_id = _signup_token(client, "dup@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # User opts in to keeping receipt images
    client.patch("/api/profile", headers=headers, json={"keep_receipt_image": True})

    # Existing expense
    db.create_expense(
        user_id,
        ExpenseCreate(
            vendor="Uber",
            purchase_date=date(2026, 3, 5),
            currency="USD",
            total_amount=Decimal("23.40"),
            category="Transport",
        ),
    )

    async def dup_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        return json.dumps(
            {
                "vendor": "Uber",
                "purchase_date": "2026-03-05",
                "currency": "USD",
                "total_amount": 23.40,
                "category": "Transport",
                "items": [],
                "low_confidence_fields": [],
            }
        )

    set_gemini_caller_for_tests(dup_gemini)
    try:
        resp = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("uber.pdf", PDF_BYTES, "application/pdf")},
        )
    finally:
        set_gemini_caller_for_tests(None)

    assert resp.status_code == 201
    body = resp.json()
    assert body["draft"]["is_duplicate"] is True
    assert body["draft"]["image_url"] == f"/api/receipts/{body['id']}/image"
    img_resp = client.get(body["draft"]["image_url"], headers=headers)
    assert img_resp.status_code == 200
    assert img_resp.content == PDF_BYTES
    # Cleanup memory storage
    receipt_storage._memory_objects.clear()


def test_rate_limit_enforced_per_user(client: TestClient) -> None:
    token, _ = _signup_token(client, "ratelimit@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    async def ok_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        return json.dumps(
            {
                "vendor": "Shop",
                "purchase_date": "2026-03-01",
                "currency": "USD",
                "total_amount": 5.00,
                "category": "Other",
                "items": [],
                "low_confidence_fields": [],
            }
        )

    limit = get_settings().rate_limit_uploads_per_hour
    set_gemini_caller_for_tests(ok_gemini)
    try:
        for _ in range(limit):
            r = client.post(
                "/api/receipts",
                headers=headers,
                files={"file": ("r.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert r.status_code == 201
        blocked = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("r.jpg", JPEG_BYTES, "image/jpeg")},
        )
        assert blocked.status_code == 429
    finally:
        set_gemini_caller_for_tests(None)
        rate_limiter.reset()


def test_ten_receipt_fixtures_accuracy(client: TestClient) -> None:
    fixtures_path = Path(__file__).resolve().parent / "fixtures" / "receipts_10.json"
    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    assert len(fixtures) == 10

    token, _ = _signup_token(client, "accuracy@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    fields_checked = 0
    fields_matched = 0

    for fx in fixtures:
        raw_payload = json.dumps(fx["gemini_response"])

        async def mock_gemini(
            file_bytes: bytes,
            mime_type: str,
            prompt: str,
            settings: Settings,
            payload: str = raw_payload,
        ) -> str:
            return payload

        mime = fx["mime_type"]
        sample_bytes = (
            JPEG_BYTES if mime == "image/jpeg" else PNG_BYTES if mime == "image/png" else PDF_BYTES
        )
        set_gemini_caller_for_tests(mock_gemini)
        try:
            resp = client.post(
                "/api/receipts",
                headers=headers,
                files={"file": (f"{fx['name']}.bin", sample_bytes, mime)},
            )
        finally:
            set_gemini_caller_for_tests(None)

        assert resp.status_code == 201
        draft = resp.json()["draft"]
        exp = fx["expected"]
        expected_date = date.today().isoformat() if exp["purchase_date"] == "TODAY" else exp["purchase_date"]

        checks = [
            draft["vendor"] == exp["vendor"],
            draft["purchase_date"] == expected_date,
            draft["currency"] == exp["currency"],
            Decimal(str(draft["total_amount"])) == Decimal(exp["total_amount"]),
            draft["category"] == exp["category"],
            len(draft["items"]) == exp["items_count"],
        ]
        fields_checked += len(checks)
        fields_matched += sum(1 for c in checks if c)

    assert fields_matched == fields_checked == 60
