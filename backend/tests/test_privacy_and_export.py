"""Milestone 5 tests: CSV export, account deletion, and privacy page."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.rate_limit import rate_limiter
from backend.app.routers.receipts import set_gemini_caller_for_tests
from backend.app.storage import receipt_storage

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _signup(client: TestClient, email: str) -> tuple[dict[str, str], UUID]:
    rate_limiter.reset()
    resp = client.post("/api/auth/signup", json={"email": email, "password": "password123"})
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, UUID(data["user_id"])


def test_export_csv_returns_only_user_expenses_and_escapes_formulas(client: TestClient) -> None:
    alice, _ = _signup(client, "alice5@example.com")
    bob, _ = _signup(client, "bob5@example.com")

    client.post(
        "/api/expenses",
        headers=alice,
        json={
            "vendor": "=SUM(A1:A2)",
            "purchase_date": "2026-03-11",
            "currency": "USD",
            "total_amount": 15.25,
            "category": "Dining",
        },
    )
    client.post(
        "/api/expenses",
        headers=bob,
        json={
            "vendor": "Bob Secret Shop",
            "purchase_date": "2026-03-11",
            "currency": "USD",
            "total_amount": 99.99,
            "category": "Shopping",
        },
    )

    resp = client.get("/api/export.csv", headers=alice)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    csv_text = resp.text
    assert "'=SUM(A1:A2)" in csv_text
    assert "15.25" in csv_text
    assert "Bob Secret Shop" not in csv_text


def test_delete_account_removes_rows_and_stored_files(client: TestClient) -> None:
    headers, _ = _signup(client, "delete_me@example.com")
    client.patch("/api/profile", headers=headers, json={"keep_receipt_image": True})

    async def mock_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        return json.dumps(
            {
                "vendor": "Corner Store",
                "purchase_date": "2026-03-14",
                "currency": "USD",
                "total_amount": 12.00,
                "category": "Groceries",
                "items": [],
                "low_confidence_fields": [],
            }
        )

    set_gemini_caller_for_tests(mock_gemini)
    try:
        upload = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("r.jpg", JPEG_BYTES, "image/jpeg")},
        ).json()
    finally:
        set_gemini_caller_for_tests(None)

    client.post(
        f"/api/receipts/{upload['id']}/confirm",
        headers=headers,
        json={
            "vendor": "Corner Store",
            "purchase_date": "2026-03-14",
            "currency": "USD",
            "total_amount": 12.00,
            "category": "Groceries",
        },
    )

    # Confirm image is stored before deletion
    assert client.get(f"/api/receipts/{upload['id']}/image", headers=headers).status_code == 200

    del_resp = client.delete("/api/account", headers=headers)
    assert del_resp.status_code == 204

    # Stored image and expenses are gone
    assert client.get(f"/api/receipts/{upload['id']}/image", headers=headers).status_code == 404
    assert client.get("/api/expenses", headers=headers).json() == []
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "delete_me@example.com", "password": "password123"},
        ).status_code
        == 401
    )
    receipt_storage._memory_objects.clear()


def test_privacy_page_explains_storage_retention_and_deletion() -> None:
    privacy_path = Path(__file__).resolve().parents[2] / "frontend" / "privacy.html"
    html = privacy_path.read_text(encoding="utf-8")
    assert "What we store" in html
    assert "How long we keep your data" in html
    assert "Delete my account" in html
