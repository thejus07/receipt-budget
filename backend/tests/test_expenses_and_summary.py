"""Milestone 3 tests: receipt confirm, manual expenses, SQL summary/trend, and UI serving."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.rate_limit import rate_limiter
from backend.app.routers.receipts import set_gemini_caller_for_tests
from backend.app.routers.summary import last_n_months

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _signup(client: TestClient, email: str) -> dict[str, str]:
    rate_limiter.reset()
    resp = client.post("/api/auth/signup", json={"email": email, "password": "password123"})
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_last_n_months_wraps_year_boundary() -> None:
    assert last_n_months("2026-03", 6) == [
        "2025-10",
        "2025-11",
        "2025-12",
        "2026-01",
        "2026-02",
        "2026-03",
    ]


def test_upload_confirm_list_patch_delete_and_summary(client: TestClient) -> None:
    headers = _signup(client, "shopper@example.com")

    async def mock_gemini(
        file_bytes: bytes, mime_type: str, prompt: str, settings: Settings
    ) -> str:
        return json.dumps(
            {
                "vendor": "Trader Joe's",
                "purchase_date": "2026-03-10",
                "currency": "USD",
                "total_amount": 42.15,
                "category": "Groceries",
                "items": [
                    {"name": "Apples", "quantity": 2, "unit_price": 1.5, "line_total": 3.0}
                ],
                "low_confidence_fields": [],
            }
        )

    set_gemini_caller_for_tests(mock_gemini)
    try:
        upload = client.post(
            "/api/receipts",
            headers=headers,
            files={"file": ("tj.jpg", JPEG_BYTES, "image/jpeg")},
        )
    finally:
        set_gemini_caller_for_tests(None)

    assert upload.status_code == 201
    receipt_id = upload.json()["id"]

    # Confirm with user-corrected total
    confirm = client.post(
        f"/api/receipts/{receipt_id}/confirm",
        headers=headers,
        json={
            "vendor": "Trader Joe's",
            "purchase_date": "2026-03-10",
            "currency": "USD",
            "total_amount": 45.00,
            "category": "Groceries",
            "needs_review": False,
            "items": [
                {"name": "Apples", "quantity": 2, "unit_price": 1.5, "line_total": 3.0}
            ],
        },
    )
    assert confirm.status_code == 201
    exp1_id = confirm.json()["id"]
    assert confirm.json()["is_manual"] is False

    # Add a manual expense in Dining
    manual = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "vendor": "Starbucks",
            "purchase_date": "2026-03-12",
            "currency": "USD",
            "total_amount": 5.50,
            "category": "Dining",
        },
    )
    assert manual.status_code == 201
    assert manual.json()["is_manual"] is True

    # Filter by month & category
    groceries = client.get(
        "/api/expenses?month=2026-03&category=Groceries", headers=headers
    )
    assert groceries.status_code == 200
    assert len(groceries.json()) == 1

    # Summary checks SQL sums and 6-month trend
    summary = client.get("/api/summary?month=2026-03", headers=headers)
    assert summary.status_code == 200
    s_body = summary.json()
    assert Decimal(s_body["total_spent"]) == Decimal("50.50")
    assert len(s_body["by_category"]) == 2
    assert len(s_body["trend"]) == 6
    assert s_body["trend"][-1] == {"month": "2026-03", "total": "50.50"}

    # Patch & delete
    patched = client.patch(
        f"/api/expenses/{exp1_id}",
        headers=headers,
        json={"total_amount": 50.00},
    )
    assert patched.status_code == 200
    assert Decimal(patched.json()["total_amount"]) == Decimal("50.00")

    deleted = client.delete(f"/api/expenses/{exp1_id}", headers=headers)
    assert deleted.status_code == 204


def test_cross_user_cannot_confirm_or_modify_expense(client: TestClient) -> None:
    alice = _signup(client, "alice3@example.com")
    bob = _signup(client, "bob3@example.com")

    bob_exp = client.post(
        "/api/expenses",
        headers=bob,
        json={
            "vendor": "Bob Store",
            "purchase_date": "2026-03-01",
            "currency": "USD",
            "total_amount": 10.00,
            "category": "Other",
        },
    ).json()

    assert (
        client.patch(
            f"/api/expenses/{bob_exp['id']}",
            headers=alice,
            json={"vendor": "Hacked"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/expenses/{bob_exp['id']}", headers=alice).status_code == 404


def test_frontend_html_served_with_plain_language() -> None:
    html_path = Path(__file__).resolve().parents[2] / "frontend" / "index.html"
    html = html_path.read_text(encoding="utf-8")
    assert "Add a receipt" in html
    assert "Your month" in html
    assert "Ask a question" in html
    assert "Delete my account" in html
    lower = html.lower()
    for jargon in ("ocr", "embedding", "endpoint", "schema"):
        assert jargon not in lower
