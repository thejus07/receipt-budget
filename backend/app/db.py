"""Database layer supporting PostgreSQL (with RLS session context) and in-memory test mode."""

from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterator
from uuid import UUID, uuid4

from backend.app.config import Settings, get_settings
from backend.app.models import (
    DEFAULT_CATEGORIES,
    CategoryOut,
    ExpenseCreate,
    ExpenseItemOut,
    ExpenseOut,
    ExpenseUpdate,
    ProfileOut,
    ProfileUpdate,
    ReceiptDraft,
    ReceiptOut,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class InMemoryDatabase:
    """In-memory database with strict per-user RLS enforcement for unit/integration tests."""

    def __init__(self) -> None:
        self.profiles: dict[UUID, dict[str, Any]] = {}
        self.categories: dict[UUID, dict[str, Any]] = {}
        self.receipts: dict[UUID, dict[str, Any]] = {}
        self.expenses: dict[UUID, dict[str, Any]] = {}
        self.expense_items: dict[UUID, dict[str, Any]] = {}
        self.local_users: dict[str, dict[str, Any]] = {}

    # --- Local Auth Helpers (dev/test only) ---
    def register_local_user(self, email: str, password_hash: str) -> tuple[UUID, str]:
        normalized = email.strip().lower()
        if normalized in self.local_users:
            raise ValueError("An account with this email already exists.")
        user_id = uuid4()
        self.local_users[normalized] = {
            "id": user_id,
            "email": normalized,
            "password_hash": password_hash,
        }
        return user_id, normalized

    def get_local_user(self, email: str) -> dict[str, Any] | None:
        return self.local_users.get(email.strip().lower())

    # --- Profiles & Default Categories ---
    def ensure_profile_and_defaults(self, user_id: UUID, email: str | None = None) -> ProfileOut:
        if user_id not in self.profiles:
            self.profiles[user_id] = {
                "id": user_id,
                "email": email,
                "keep_receipt_image": False,
                "country_code": "US",
                "currency": "USD",
                "created_at": _now(),
            }
            for cat_name in DEFAULT_CATEGORIES:
                cat_id = uuid4()
                self.categories[cat_id] = {
                    "id": cat_id,
                    "user_id": user_id,
                    "name": cat_name,
                    "is_default": True,
                    "created_at": _now(),
                }
        elif email and not self.profiles[user_id].get("email"):
            self.profiles[user_id]["email"] = email
        return ProfileOut(**self.profiles[user_id])

    def get_profile(self, user_id: UUID) -> ProfileOut | None:
        row = self.profiles.get(user_id)
        return ProfileOut(**row) if row else None

    def update_profile(self, user_id: UUID, patch: ProfileUpdate) -> ProfileOut:
        self.ensure_profile_and_defaults(user_id)
        row = self.profiles[user_id]
        if patch.keep_receipt_image is not None:
            row["keep_receipt_image"] = patch.keep_receipt_image
        if patch.country_code is not None:
            row["country_code"] = patch.country_code
        if patch.currency is not None:
            row["currency"] = patch.currency
        return ProfileOut(**row)

    # --- Categories ---
    def list_categories(self, user_id: UUID) -> list[CategoryOut]:
        self.ensure_profile_and_defaults(user_id)
        rows = [c for c in self.categories.values() if c["user_id"] == user_id]
        rows.sort(key=lambda c: (not c["is_default"], c["name"].lower()))
        return [CategoryOut(**r) for r in rows]

    def create_category(self, user_id: UUID, name: str) -> CategoryOut:
        self.ensure_profile_and_defaults(user_id)
        for c in self.categories.values():
            if c["user_id"] == user_id and c["name"].lower() == name.lower():
                raise ValueError("That category already exists.")
        cat_id = uuid4()
        row = {
            "id": cat_id,
            "user_id": user_id,
            "name": name,
            "is_default": False,
            "created_at": _now(),
        }
        self.categories[cat_id] = row
        return CategoryOut(**row)

    def rename_category(self, user_id: UUID, category_id: UUID, name: str) -> CategoryOut | None:
        row = self.categories.get(category_id)
        if not row or row["user_id"] != user_id:
            return None
        for cid, c in self.categories.items():
            if cid != category_id and c["user_id"] == user_id and c["name"].lower() == name.lower():
                raise ValueError("That category already exists.")
        old_name = row["name"]
        row["name"] = name
        for exp in self.expenses.values():
            if exp["user_id"] == user_id and exp["category"] == old_name:
                exp["category"] = name
        return CategoryOut(**row)

    def delete_category(self, user_id: UUID, category_id: UUID) -> bool:
        row = self.categories.get(category_id)
        if not row or row["user_id"] != user_id:
            return False
        if row["is_default"]:
            raise ValueError("Default categories can be renamed, but not deleted.")
        del self.categories[category_id]
        return True

    # --- Receipts ---
    def create_receipt(
        self,
        user_id: UUID,
        storage_path: str | None = None,
        status: str = "processing",
    ) -> ReceiptOut:
        rid = uuid4()
        row = {
            "id": rid,
            "user_id": user_id,
            "storage_path": storage_path,
            "status": status,
            "error_message": None,
            "extracted_draft": None,
            "created_at": _now(),
        }
        self.receipts[rid] = row
        return self._to_receipt_out(row)

    def get_receipt(self, user_id: UUID, receipt_id: UUID) -> ReceiptOut | None:
        row = self.receipts.get(receipt_id)
        if not row or row["user_id"] != user_id:
            return None
        return self._to_receipt_out(row)

    def get_receipt_storage_path(self, user_id: UUID, receipt_id: UUID) -> str | None:
        row = self.receipts.get(receipt_id)
        if not row or row["user_id"] != user_id:
            return None
        return row.get("storage_path")

    def update_receipt(
        self,
        user_id: UUID,
        receipt_id: UUID,
        status: str,
        error_message: str | None = None,
        draft: ReceiptDraft | None = None,
        storage_path: str | None = ...,  # type: ignore[assignment]
    ) -> ReceiptOut | None:
        row = self.receipts.get(receipt_id)
        if not row or row["user_id"] != user_id:
            return None
        row["status"] = status
        row["error_message"] = error_message
        row["extracted_draft"] = draft.model_dump(mode="json") if draft else None
        if storage_path is not ...:
            row["storage_path"] = storage_path
        return self._to_receipt_out(row)

    @staticmethod
    def _to_receipt_out(row: dict[str, Any]) -> ReceiptOut:
        draft_data = row.get("extracted_draft")
        draft = ReceiptDraft(**draft_data) if draft_data else None
        return ReceiptOut(
            id=row["id"],
            user_id=row["user_id"],
            status=row["status"],
            error_message=row.get("error_message"),
            draft=draft,
            created_at=row["created_at"],
        )

    # --- Expenses ---
    def has_duplicate_expense(
        self, user_id: UUID, vendor: str, purchase_date: date, total_amount: Decimal
    ) -> bool:
        target_vendor = vendor.strip().lower()
        for exp in self.expenses.values():
            if (
                exp["user_id"] == user_id
                and exp["vendor"].strip().lower() == target_vendor
                and exp["purchase_date"] == purchase_date
                and Decimal(str(exp["total_amount"])) == total_amount
            ):
                return True
        return False

    def create_expense(
        self,
        user_id: UUID,
        data: ExpenseCreate,
        receipt_id: UUID | None = None,
        is_manual: bool = False,
        embedding: list[float] | None = None,
    ) -> ExpenseOut:
        eid = uuid4()
        row = {
            "id": eid,
            "user_id": user_id,
            "receipt_id": receipt_id,
            "vendor": data.vendor,
            "purchase_date": data.purchase_date,
            "currency": data.currency,
            "total_amount": Decimal(str(data.total_amount)).quantize(Decimal("0.01")),
            "category": data.category,
            "needs_review": data.needs_review,
            "is_manual": is_manual,
            "created_at": _now(),
            "search_embedding": embedding,
        }
        self.expenses[eid] = row
        items_out: list[ExpenseItemOut] = []
        for item in data.items:
            iid = uuid4()
            item_row = {
                "id": iid,
                "expense_id": eid,
                "user_id": user_id,
                "name": item.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.line_total,
            }
            self.expense_items[iid] = item_row
            items_out.append(ExpenseItemOut(**item_row))
        return ExpenseOut(**{k: v for k, v in row.items() if k != "search_embedding"}, items=items_out)

    def get_expense(self, user_id: UUID, expense_id: UUID) -> ExpenseOut | None:
        row = self.expenses.get(expense_id)
        if not row or row["user_id"] != user_id:
            return None
        items = [
            ExpenseItemOut(**it)
            for it in self.expense_items.values()
            if it["expense_id"] == expense_id and it["user_id"] == user_id
        ]
        return ExpenseOut(**{k: v for k, v in row.items() if k != "search_embedding"}, items=items)

    def list_expenses(
        self,
        user_id: UUID,
        month: str | None = None,
        category: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        vendor: str | None = None,
    ) -> list[ExpenseOut]:
        results: list[ExpenseOut] = []
        for row in self.expenses.values():
            if row["user_id"] != user_id:
                continue
            pdate: date = row["purchase_date"]
            if month and pdate.strftime("%Y-%m") != month:
                continue
            if category and row["category"].lower() != category.lower():
                continue
            if start_date and pdate < start_date:
                continue
            if end_date and pdate > end_date:
                continue
            if vendor and vendor.lower() not in row["vendor"].lower():
                continue
            items = [
                ExpenseItemOut(**it)
                for it in self.expense_items.values()
                if it["expense_id"] == row["id"] and it["user_id"] == user_id
            ]
            results.append(
                ExpenseOut(**{k: v for k, v in row.items() if k != "search_embedding"}, items=items)
            )
        results.sort(key=lambda e: (e.purchase_date, e.created_at), reverse=True)
        return results

    def update_expense(
        self, user_id: UUID, expense_id: UUID, patch: ExpenseUpdate
    ) -> ExpenseOut | None:
        row = self.expenses.get(expense_id)
        if not row or row["user_id"] != user_id:
            return None
        for field in ("vendor", "purchase_date", "currency", "total_amount", "category", "needs_review"):
            val = getattr(patch, field)
            if val is not None:
                row[field] = val
        return self.get_expense(user_id, expense_id)

    def delete_expense(self, user_id: UUID, expense_id: UUID) -> bool:
        row = self.expenses.get(expense_id)
        if not row or row["user_id"] != user_id:
            return False
        del self.expenses[expense_id]
        to_delete = [
            iid
            for iid, it in self.expense_items.items()
            if it["expense_id"] == expense_id and it["user_id"] == user_id
        ]
        for iid in to_delete:
            del self.expense_items[iid]
        return True

    def get_monthly_totals(self, user_id: UUID, month: str) -> list[dict[str, Any]]:
        totals: dict[str, Decimal] = {}
        for row in self.expenses.values():
            if row["user_id"] != user_id:
                continue
            if row["purchase_date"].strftime("%Y-%m") != month:
                continue
            cat = row["category"]
            totals[cat] = totals.get(cat, Decimal("0.00")) + Decimal(str(row["total_amount"]))
        return sorted(
            [{"category": k, "total": v.quantize(Decimal("0.01"))} for k, v in totals.items()],
            key=lambda x: x["total"],
            reverse=True,
        )

    def get_monthly_trend(self, user_id: UUID, months: list[str]) -> list[dict[str, Any]]:
        by_month: dict[str, Decimal] = {m: Decimal("0.00") for m in months}
        for row in self.expenses.values():
            if row["user_id"] != user_id:
                continue
            m = row["purchase_date"].strftime("%Y-%m")
            if m in by_month:
                by_month[m] += Decimal(str(row["total_amount"]))
        return [{"month": m, "total": by_month[m].quantize(Decimal("0.01"))} for m in months]

    def vector_search_expenses(
        self,
        user_id: UUID,
        query_embedding: list[float],
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 10,
        min_similarity: float = 0.35,
    ) -> list[ExpenseOut]:
        scored: list[tuple[float, ExpenseOut]] = []
        for row in self.expenses.values():
            if row["user_id"] != user_id:
                continue
            pdate: date = row["purchase_date"]
            if start_date and pdate < start_date:
                continue
            if end_date and pdate > end_date:
                continue
            emb = row.get("search_embedding")
            if not emb:
                continue
            sim = _cosine_similarity(query_embedding, emb)
            if sim >= min_similarity:
                exp = self.get_expense(user_id, row["id"])
                if exp:
                    scored.append((sim, exp))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [exp for _, exp in scored[:limit]]

    def delete_user_data(self, user_id: UUID) -> list[str]:
        storage_paths = [
            r["storage_path"]
            for r in self.receipts.values()
            if r["user_id"] == user_id and r.get("storage_path")
        ]
        self.expense_items = {
            k: v for k, v in self.expense_items.items() if v["user_id"] != user_id
        }
        self.expenses = {k: v for k, v in self.expenses.items() if v["user_id"] != user_id}
        self.receipts = {k: v for k, v in self.receipts.items() if v["user_id"] != user_id}
        self.categories = {k: v for k, v in self.categories.items() if v["user_id"] != user_id}
        self.profiles.pop(user_id, None)
        self.local_users = {k: v for k, v in self.local_users.items() if v["id"] != user_id}
        return storage_paths


class PostgresDatabase:
    """PostgreSQL database backend that sets `app.current_user_id` per transaction for RLS."""

    def __init__(self, dsn: str) -> None:
        import psycopg2
        import psycopg2.extras
        import psycopg2.pool

        self._psycopg2 = psycopg2
        self._pool = psycopg2.pool.ThreadedConnectionPool(minconn=1, maxconn=10, dsn=dsn)
        psycopg2.extras.register_uuid()

    @contextmanager
    def _user_cursor(self, user_id: UUID) -> Iterator[Any]:
        import psycopg2.extras

        conn = self._pool.getconn()
        try:
            with conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("SELECT set_config('app.current_user_id', %s, true)", (str(user_id),))
                    yield cur
        finally:
            self._pool.putconn(conn)

    def ensure_profile_and_defaults(self, user_id: UUID, email: str | None = None) -> ProfileOut:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                """
                INSERT INTO profiles (id, email)
                VALUES (%s, %s)
                ON CONFLICT (id) DO UPDATE SET email = COALESCE(profiles.email, EXCLUDED.email)
                RETURNING id, email, keep_receipt_image, country_code, currency, created_at
                """,
                (user_id, email),
            )
            profile_row = dict(cur.fetchone())
            for cat_name in DEFAULT_CATEGORIES:
                cur.execute(
                    """
                    INSERT INTO categories (user_id, name, is_default)
                    VALUES (%s, %s, true)
                    ON CONFLICT (user_id, name) DO NOTHING
                    """,
                    (user_id, cat_name),
                )
            return ProfileOut(**profile_row)

    def get_profile(self, user_id: UUID) -> ProfileOut | None:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT id, email, keep_receipt_image, country_code, currency, created_at "
                "FROM profiles WHERE id = %s",
                (user_id,),
            )
            row = cur.fetchone()
            return ProfileOut(**dict(row)) if row else None

    def update_profile(self, user_id: UUID, patch: ProfileUpdate) -> ProfileOut:
        self.ensure_profile_and_defaults(user_id)
        updates: list[str] = []
        params: list[Any] = []
        if patch.keep_receipt_image is not None:
            updates.append("keep_receipt_image = %s")
            params.append(patch.keep_receipt_image)
        if patch.country_code is not None:
            updates.append("country_code = %s")
            params.append(patch.country_code)
        if patch.currency is not None:
            updates.append("currency = %s")
            params.append(patch.currency)
        if not updates:
            return self.get_profile(user_id)  # type: ignore[return-value]
        params.append(user_id)
        with self._user_cursor(user_id) as cur:
            cur.execute(
                f"UPDATE profiles SET {', '.join(updates)} WHERE id = %s "
                "RETURNING id, email, keep_receipt_image, country_code, currency, created_at",
                params,
            )
            return ProfileOut(**dict(cur.fetchone()))

    def list_categories(self, user_id: UUID) -> list[CategoryOut]:
        self.ensure_profile_and_defaults(user_id)
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT id, user_id, name, is_default, created_at FROM categories "
                "ORDER BY is_default DESC, lower(name) ASC"
            )
            return [CategoryOut(**dict(r)) for r in cur.fetchall()]

    def create_category(self, user_id: UUID, name: str) -> CategoryOut:
        self.ensure_profile_and_defaults(user_id)
        with self._user_cursor(user_id) as cur:
            try:
                cur.execute(
                    "INSERT INTO categories (user_id, name, is_default) VALUES (%s, %s, false) "
                    "RETURNING id, user_id, name, is_default, created_at",
                    (user_id, name),
                )
            except self._psycopg2.IntegrityError as exc:
                raise ValueError("That category already exists.") from exc
            return CategoryOut(**dict(cur.fetchone()))

    def rename_category(self, user_id: UUID, category_id: UUID, name: str) -> CategoryOut | None:
        with self._user_cursor(user_id) as cur:
            cur.execute("SELECT name FROM categories WHERE id = %s", (category_id,))
            existing = cur.fetchone()
            if not existing:
                return None
            old_name = existing["name"]
            try:
                cur.execute(
                    "UPDATE categories SET name = %s WHERE id = %s "
                    "RETURNING id, user_id, name, is_default, created_at",
                    (name, category_id),
                )
            except self._psycopg2.IntegrityError as exc:
                raise ValueError("That category already exists.") from exc
            updated = dict(cur.fetchone())
            cur.execute("UPDATE expenses SET category = %s WHERE category = %s", (name, old_name))
            return CategoryOut(**updated)

    def delete_category(self, user_id: UUID, category_id: UUID) -> bool:
        with self._user_cursor(user_id) as cur:
            cur.execute("SELECT is_default FROM categories WHERE id = %s", (category_id,))
            row = cur.fetchone()
            if not row:
                return False
            if row["is_default"]:
                raise ValueError("Default categories can be renamed, but not deleted.")
            cur.execute("DELETE FROM categories WHERE id = %s", (category_id,))
            return cur.rowcount > 0

    def create_receipt(
        self,
        user_id: UUID,
        storage_path: str | None = None,
        status: str = "processing",
    ) -> ReceiptOut:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "INSERT INTO receipts (user_id, storage_path, status) VALUES (%s, %s, %s) "
                "RETURNING id, user_id, status, error_message, extracted_draft, created_at",
                (user_id, storage_path, status),
            )
            return self._row_to_receipt_out(dict(cur.fetchone()))

    def get_receipt(self, user_id: UUID, receipt_id: UUID) -> ReceiptOut | None:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT id, user_id, status, error_message, extracted_draft, created_at "
                "FROM receipts WHERE id = %s",
                (receipt_id,),
            )
            row = cur.fetchone()
            return self._row_to_receipt_out(dict(row)) if row else None

    def get_receipt_storage_path(self, user_id: UUID, receipt_id: UUID) -> str | None:
        with self._user_cursor(user_id) as cur:
            cur.execute("SELECT storage_path FROM receipts WHERE id = %s", (receipt_id,))
            row = cur.fetchone()
            return row["storage_path"] if row else None

    def update_receipt(
        self,
        user_id: UUID,
        receipt_id: UUID,
        status: str,
        error_message: str | None = None,
        draft: ReceiptDraft | None = None,
        storage_path: str | None = ...,  # type: ignore[assignment]
    ) -> ReceiptOut | None:
        draft_json = json.dumps(draft.model_dump(mode="json")) if draft else None
        with self._user_cursor(user_id) as cur:
            if storage_path is ...:
                cur.execute(
                    "UPDATE receipts SET status = %s, error_message = %s, extracted_draft = %s::jsonb "
                    "WHERE id = %s "
                    "RETURNING id, user_id, status, error_message, extracted_draft, created_at",
                    (status, error_message, draft_json, receipt_id),
                )
            else:
                cur.execute(
                    "UPDATE receipts SET status = %s, error_message = %s, extracted_draft = %s::jsonb, "
                    "storage_path = %s WHERE id = %s "
                    "RETURNING id, user_id, status, error_message, extracted_draft, created_at",
                    (status, error_message, draft_json, storage_path, receipt_id),
                )
            row = cur.fetchone()
            return self._row_to_receipt_out(dict(row)) if row else None

    @staticmethod
    def _row_to_receipt_out(row: dict[str, Any]) -> ReceiptOut:
        draft_data = row.get("extracted_draft")
        draft = ReceiptDraft(**draft_data) if draft_data else None
        return ReceiptOut(
            id=row["id"],
            user_id=row["user_id"],
            status=row["status"],
            error_message=row.get("error_message"),
            draft=draft,
            created_at=row["created_at"],
        )

    def has_duplicate_expense(
        self, user_id: UUID, vendor: str, purchase_date: date, total_amount: Decimal
    ) -> bool:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT 1 FROM expenses WHERE lower(vendor) = lower(%s) "
                "AND purchase_date = %s AND total_amount = %s LIMIT 1",
                (vendor.strip(), purchase_date, total_amount),
            )
            return cur.fetchone() is not None

    def create_expense(
        self,
        user_id: UUID,
        data: ExpenseCreate,
        receipt_id: UUID | None = None,
        is_manual: bool = False,
        embedding: list[float] | None = None,
    ) -> ExpenseOut:
        emb_str = f"[{','.join(str(x) for x in embedding)}]" if embedding else None
        with self._user_cursor(user_id) as cur:
            cur.execute(
                """
                INSERT INTO expenses
                  (user_id, receipt_id, vendor, purchase_date, currency, total_amount,
                   category, needs_review, is_manual, search_embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                RETURNING id, user_id, receipt_id, vendor, purchase_date, currency,
                          total_amount, category, needs_review, is_manual, created_at
                """,
                (
                    user_id,
                    receipt_id,
                    data.vendor,
                    data.purchase_date,
                    data.currency,
                    data.total_amount,
                    data.category,
                    data.needs_review,
                    is_manual,
                    emb_str,
                ),
            )
            exp_row = dict(cur.fetchone())
            items_out: list[ExpenseItemOut] = []
            for item in data.items:
                cur.execute(
                    """
                    INSERT INTO expense_items
                      (expense_id, user_id, name, quantity, unit_price, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, expense_id, name, quantity, unit_price, line_total
                    """,
                    (
                        exp_row["id"],
                        user_id,
                        item.name,
                        item.quantity,
                        item.unit_price,
                        item.line_total,
                    ),
                )
                items_out.append(ExpenseItemOut(**dict(cur.fetchone())))
            return ExpenseOut(**exp_row, items=items_out)

    def get_expense(self, user_id: UUID, expense_id: UUID) -> ExpenseOut | None:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT id, user_id, receipt_id, vendor, purchase_date, currency, "
                "total_amount, category, needs_review, is_manual, created_at "
                "FROM expenses WHERE id = %s",
                (expense_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            cur.execute(
                "SELECT id, expense_id, name, quantity, unit_price, line_total "
                "FROM expense_items WHERE expense_id = %s",
                (expense_id,),
            )
            items = [ExpenseItemOut(**dict(it)) for it in cur.fetchall()]
            return ExpenseOut(**dict(row), items=items)

    def list_expenses(
        self,
        user_id: UUID,
        month: str | None = None,
        category: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        vendor: str | None = None,
    ) -> list[ExpenseOut]:
        clauses: list[str] = []
        params: list[Any] = []
        if month:
            clauses.append("to_char(purchase_date, 'YYYY-MM') = %s")
            params.append(month)
        if category:
            clauses.append("lower(category) = lower(%s)")
            params.append(category)
        if start_date:
            clauses.append("purchase_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("purchase_date <= %s")
            params.append(end_date)
        if vendor:
            clauses.append("vendor ILIKE %s")
            params.append(f"%{vendor}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._user_cursor(user_id) as cur:
            cur.execute(
                f"SELECT id, user_id, receipt_id, vendor, purchase_date, currency, "
                f"total_amount, category, needs_review, is_manual, created_at "
                f"FROM expenses {where} ORDER BY purchase_date DESC, created_at DESC",
                params,
            )
            rows = [dict(r) for r in cur.fetchall()]
            out: list[ExpenseOut] = []
            for r in rows:
                cur.execute(
                    "SELECT id, expense_id, name, quantity, unit_price, line_total "
                    "FROM expense_items WHERE expense_id = %s",
                    (r["id"],),
                )
                items = [ExpenseItemOut(**dict(it)) for it in cur.fetchall()]
                out.append(ExpenseOut(**r, items=items))
            return out

    def update_expense(
        self, user_id: UUID, expense_id: UUID, patch: ExpenseUpdate
    ) -> ExpenseOut | None:
        updates: list[str] = []
        params: list[Any] = []
        for field in ("vendor", "purchase_date", "currency", "total_amount", "category", "needs_review"):
            val = getattr(patch, field)
            if val is not None:
                updates.append(f"{field} = %s")
                params.append(val)
        if not updates:
            return self.get_expense(user_id, expense_id)
        params.append(expense_id)
        with self._user_cursor(user_id) as cur:
            cur.execute(f"UPDATE expenses SET {', '.join(updates)} WHERE id = %s", params)
            if cur.rowcount == 0:
                return None
        return self.get_expense(user_id, expense_id)

    def delete_expense(self, user_id: UUID, expense_id: UUID) -> bool:
        with self._user_cursor(user_id) as cur:
            cur.execute("DELETE FROM expenses WHERE id = %s", (expense_id,))
            return cur.rowcount > 0

    def get_monthly_totals(self, user_id: UUID, month: str) -> list[dict[str, Any]]:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT category, total FROM monthly_totals WHERE month = %s ORDER BY total DESC",
                (month,),
            )
            return [{"category": r["category"], "total": r["total"]} for r in cur.fetchall()]

    def get_monthly_trend(self, user_id: UUID, months: list[str]) -> list[dict[str, Any]]:
        with self._user_cursor(user_id) as cur:
            cur.execute(
                "SELECT month, SUM(total)::numeric(12, 2) AS total "
                "FROM monthly_totals WHERE month = ANY(%s) GROUP BY month",
                (months,),
            )
            rows = {r["month"]: r["total"] for r in cur.fetchall()}
            return [{"month": m, "total": rows.get(m, Decimal("0.00"))} for m in months]

    def vector_search_expenses(
        self,
        user_id: UUID,
        query_embedding: list[float],
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 10,
        min_similarity: float = 0.35,
    ) -> list[ExpenseOut]:
        emb_str = f"[{','.join(str(x) for x in query_embedding)}]"
        clauses = ["search_embedding IS NOT NULL"]
        params: list[Any] = [emb_str]
        if start_date:
            clauses.append("purchase_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("purchase_date <= %s")
            params.append(end_date)
        params.extend([emb_str, min_similarity, emb_str, limit])
        with self._user_cursor(user_id) as cur:
            cur.execute(
                f"""
                SELECT id, user_id, receipt_id, vendor, purchase_date, currency,
                       total_amount, category, needs_review, is_manual, created_at
                FROM expenses
                WHERE {' AND '.join(clauses)}
                  AND (1 - (search_embedding <=> %s::vector)) >= %s
                ORDER BY search_embedding <=> %s::vector ASC
                LIMIT %s
                """,
                params,
            )
            rows = [dict(r) for r in cur.fetchall()]
            return [ExpenseOut(**r, items=[]) for r in rows]

    def delete_user_data(self, user_id: UUID) -> list[str]:
        with self._user_cursor(user_id) as cur:
            cur.execute("SELECT storage_path FROM receipts WHERE storage_path IS NOT NULL")
            paths = [r["storage_path"] for r in cur.fetchall()]
            cur.execute("DELETE FROM expense_items")
            cur.execute("DELETE FROM expenses")
            cur.execute("DELETE FROM receipts")
            cur.execute("DELETE FROM categories")
            cur.execute("DELETE FROM profiles WHERE id = %s", (user_id,))
            return paths


_db_instance: InMemoryDatabase | PostgresDatabase | None = None


def get_db(settings: Settings | None = None) -> InMemoryDatabase | PostgresDatabase:
    """Return the configured database singleton."""
    global _db_instance
    if _db_instance is not None:
        return _db_instance
    cfg = settings or get_settings()
    if cfg.database_url and cfg.app_env != "test":
        _db_instance = PostgresDatabase(cfg.database_url)
    else:
        _db_instance = InMemoryDatabase()
    return _db_instance


def reset_db_for_tests(db: InMemoryDatabase | None = None) -> InMemoryDatabase:
    """Reset the database singleton to a fresh InMemoryDatabase for testing."""
    global _db_instance
    _db_instance = db or InMemoryDatabase()
    return _db_instance
