"""Milestone 1 tests: Auth, JWT verification, default categories, and RLS isolation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.auth import create_hs256_token
from backend.app.config import get_settings
from backend.app.db import InMemoryDatabase
from backend.app.models import DEFAULT_CATEGORIES, ExpenseCreate, ExpenseItemIn


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_signup_login_and_profile_defaults(client: TestClient) -> None:
    signup_resp = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert signup_resp.status_code == 201
    token = signup_resp.json()["access_token"]

    profile_resp = client.get("/api/profile", headers=_auth_header(token))
    assert profile_resp.status_code == 200
    profile = profile_resp.json()
    assert profile["email"] == "alice@example.com"
    assert profile["keep_receipt_image"] is False
    assert profile["currency"] == "USD"

    cats_resp = client.get("/api/categories", headers=_auth_header(token))
    assert cats_resp.status_code == 200
    names = [c["name"] for c in cats_resp.json()]
    for default_name in DEFAULT_CATEGORIES:
        assert default_name in names

    login_resp = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["email"] == "alice@example.com"

    admin_resp = client.post(
        "/api/auth/login",
        json={"email": "admin", "password": "Admin@123"},
    )
    assert admin_resp.status_code == 200
    assert admin_resp.json()["email"] == "admin"


def test_jwt_validation_rejects_missing_tampered_and_expired(client: TestClient) -> None:
    assert client.get("/api/profile").status_code == 401

    assert (
        client.get("/api/profile", headers=_auth_header("not.a.valid.jwt")).status_code == 401
    )

    expired_token = create_hs256_token(
        uuid4(),
        "expired@example.com",
        get_settings().jwt_secret,
        expires_in_seconds=-10,
    )
    assert client.get("/api/profile", headers=_auth_header(expired_token)).status_code == 401

    bad_sig_token = create_hs256_token(uuid4(), "evil@example.com", "wrong-secret")
    assert client.get("/api/profile", headers=_auth_header(bad_sig_token)).status_code == 401


def test_category_create_rename_and_delete(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/signup",
        json={"email": "cats@example.com", "password": "password123"},
    )
    token = resp.json()["access_token"]

    create_resp = client.post(
        "/api/categories",
        json={"name": "Pets"},
        headers=_auth_header(token),
    )
    assert create_resp.status_code == 201
    pet_id = create_resp.json()["id"]

    rename_resp = client.patch(
        f"/api/categories/{pet_id}",
        json={"name": "Pet Care"},
        headers=_auth_header(token),
    )
    assert rename_resp.status_code == 200
    assert rename_resp.json()["name"] == "Pet Care"

    del_resp = client.delete(f"/api/categories/{pet_id}", headers=_auth_header(token))
    assert del_resp.status_code == 204


def test_rls_user_isolation_across_all_tables(client: TestClient, db: InMemoryDatabase) -> None:
    alice = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "password123"},
    ).json()
    bob = client.post(
        "/api/auth/signup",
        json={"email": "bob@example.com", "password": "password123"},
    ).json()

    alice_id = alice["user_id"]
    bob_id = bob["user_id"]

    # Bob creates a custom category, a receipt, and an expense with items
    bob_cat = client.post(
        "/api/categories",
        json={"name": "Bob Secret"},
        headers=_auth_header(bob["access_token"]),
    ).json()

    from uuid import UUID

    bob_uuid = UUID(bob_id)
    alice_uuid = UUID(alice_id)

    bob_receipt = db.create_receipt(bob_uuid, storage_path="bob/r1.jpg", status="ready")
    bob_expense = db.create_expense(
        bob_uuid,
        ExpenseCreate(
            vendor="Bob's Coffee",
            purchase_date=date(2026, 3, 15),
            currency="USD",
            total_amount=Decimal("12.50"),
            category="Dining",
            items=[
                ExpenseItemIn(
                    name="Latte",
                    quantity=Decimal("1"),
                    unit_price=Decimal("12.50"),
                    line_total=Decimal("12.50"),
                )
            ],
        ),
        receipt_id=bob_receipt.id,
    )

    # Alice cannot read, rename, or delete Bob's category via API
    alice_cats = client.get("/api/categories", headers=_auth_header(alice["access_token"])).json()
    assert all(c["name"] != "Bob Secret" for c in alice_cats)

    assert (
        client.patch(
            f"/api/categories/{bob_cat['id']}",
            json={"name": "Stolen"},
            headers=_auth_header(alice["access_token"]),
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/categories/{bob_cat['id']}",
            headers=_auth_header(alice["access_token"]),
        ).status_code
        == 404
    )

    # Alice cannot read or modify Bob's receipt or expense
    assert db.get_receipt(alice_uuid, bob_receipt.id) is None
    assert db.get_expense(alice_uuid, bob_expense.id) is None
    assert db.list_expenses(alice_uuid) == []
    assert db.delete_expense(alice_uuid, bob_expense.id) is False
    # Bob's data remains intact
    assert db.get_expense(bob_uuid, bob_expense.id) is not None


def test_sql_migration_has_rls_on_every_table() -> None:
    sql_path = Path(__file__).resolve().parents[1] / "migrations" / "001_init.sql"
    sql = sql_path.read_text(encoding="utf-8")

    for table in ("profiles", "categories", "receipts", "expenses", "expense_items"):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;" in sql
        assert f"ON {table}" in sql

    assert "CREATE OR REPLACE VIEW monthly_totals" in sql
    assert "security_invoker = true" in sql
    assert "CREATE OR REPLACE FUNCTION app_current_user_id()" in sql
