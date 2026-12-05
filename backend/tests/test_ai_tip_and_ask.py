"""Milestone 4 tests: Claude monthly tip privacy, structured Q&A, and pgvector fuzzy search."""

from __future__ import annotations

import json
from decimal import Decimal

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.rate_limit import rate_limiter
from backend.app.services.ai_assistant import set_claude_caller_for_tests
from backend.app.services.embeddings import set_embedding_caller_for_tests


def _signup(client: TestClient, email: str) -> dict[str, str]:
    rate_limiter.reset()
    resp = client.post("/api/auth/signup", json={"email": email, "password": "password123"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_monthly_tip_receives_only_category_totals_no_vendors(client: TestClient) -> None:
    headers = _signup(client, "tip@example.com")
    client.post(
        "/api/expenses",
        headers=headers,
        json={
            "vendor": "Secret Vendor XYZ",
            "purchase_date": "2026-03-10",
            "currency": "USD",
            "total_amount": 85.00,
            "category": "Groceries",
        },
    )

    captured_prompts: list[str] = []

    async def mock_claude(system_prompt: str, user_prompt: str, settings: Settings) -> str:
        captured_prompts.append(user_prompt)
        return "Try planning a weekly grocery list to keep food costs steady."

    set_claude_caller_for_tests(mock_claude)
    try:
        resp = client.get("/api/summary?month=2026-03", headers=headers)
    finally:
        set_claude_caller_for_tests(None)

    assert resp.status_code == 200
    assert "weekly grocery list" in resp.json()["tip"]
    assert len(captured_prompts) == 1
    assert "Groceries" in captured_prompts[0]
    assert "Secret Vendor XYZ" not in captured_prompts[0]


def test_ask_exact_sql_and_fuzzy_pgvector_match(client: TestClient) -> None:
    headers = _signup(client, "ask@example.com")

    async def mock_embed(text: str, settings: Settings) -> list[float]:
        lower = text.lower()
        # Semantic vector: [coffee_dim, ride_dim, grocery_dim]
        if "starbucks" in lower or "latte" in lower or "coffee" in lower:
            return [0.95, 0.05, 0.0]
        if "uber" in lower or "ride" in lower:
            return [0.05, 0.95, 0.0]
        return [0.0, 0.0, 1.0]

    set_embedding_caller_for_tests(mock_embed)
    try:
        client.post(
            "/api/expenses",
            headers=headers,
            json={
                "vendor": "Starbucks",
                "purchase_date": "2026-03-04",
                "currency": "USD",
                "total_amount": 6.45,
                "category": "Dining",
                "items": [{"name": "Grande Latte", "quantity": 1, "unit_price": 6.45, "line_total": 6.45}],
            },
        )
        client.post(
            "/api/expenses",
            headers=headers,
            json={
                "vendor": "Uber",
                "purchase_date": "2026-03-08",
                "currency": "USD",
                "total_amount": 22.00,
                "category": "Transport",
            },
        )

        # 1. Exact SQL vendor query: "How much did I spend on Uber in March?"
        async def mock_claude_uber(system_prompt: str, user_prompt: str, settings: Settings) -> str:
            if "Parse the user's spending question" in system_prompt:
                return json.dumps(
                    {
                        "start_date": "2026-03-01",
                        "end_date": "2026-03-31",
                        "vendor": "Uber",
                        "category": None,
                        "fuzzy_query": "Uber",
                    }
                )
            assert "22.00" in user_prompt
            return "You spent $22.00 on Uber in March."

        set_claude_caller_for_tests(mock_claude_uber)
        uber_resp = client.post(
            "/api/ask",
            headers=headers,
            json={"question": "How much did I spend on Uber in March?"},
        )
        assert uber_resp.status_code == 200
        assert Decimal(str(uber_resp.json()["total_amount"])) == Decimal("22.00")
        assert len(uber_resp.json()["expenses"]) == 1

        # 2. Fuzzy semantic query: "coffee" should match "Starbucks" via embedding similarity
        async def mock_claude_coffee(system_prompt: str, user_prompt: str, settings: Settings) -> str:
            if "Parse the user's spending question" in system_prompt:
                return json.dumps(
                    {
                        "start_date": "2026-03-01",
                        "end_date": "2026-03-31",
                        "vendor": "coffee",
                        "category": None,
                        "fuzzy_query": "coffee",
                    }
                )
            assert "Starbucks" in user_prompt
            return "You spent $6.45 on coffee at Starbucks."

        set_claude_caller_for_tests(mock_claude_coffee)
        coffee_resp = client.post(
            "/api/ask",
            headers=headers,
            json={"question": "How much did I spend on coffee in March?"},
        )
        assert coffee_resp.status_code == 200
        assert Decimal(str(coffee_resp.json()["total_amount"])) == Decimal("6.45")
        assert coffee_resp.json()["expenses"][0]["vendor"] == "Starbucks"

        # 3. Nothing matches -> says so without inventing amounts
        async def mock_claude_none(system_prompt: str, user_prompt: str, settings: Settings) -> str:
            return json.dumps(
                {
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-31",
                    "vendor": "Airlines",
                    "category": None,
                    "fuzzy_query": "Airlines",
                }
            )

        set_claude_caller_for_tests(mock_claude_none)
        none_resp = client.post(
            "/api/ask",
            headers=headers,
            json={"question": "How much did I spend on Airlines in January?"},
        )
        assert none_resp.status_code == 200
        assert "couldn't find any matching expenses" in none_resp.json()["answer"].lower()
        assert none_resp.json()["expenses"] == []
    finally:
        set_claude_caller_for_tests(None)
        set_embedding_caller_for_tests(None)
