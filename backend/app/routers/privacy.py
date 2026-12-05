"""CSV export and account deletion endpoints."""

from __future__ import annotations

import csv
import io

import httpx
from fastapi import APIRouter, Depends, Response, status

from backend.app.auth import get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import UserContext
from backend.app.storage import receipt_storage

router = APIRouter(tags=["privacy"])


def _safe_csv_cell(value: str) -> str:
    """Prevent spreadsheet formula injection in exported CSV cells."""
    if value and value[0] in ("=", "+", "-", "@"):
        return f"'{value}"
    return value


@router.get("/api/export.csv")
async def export_expenses_csv(
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Export all of the authenticated user's expenses as a CSV file."""
    db = get_db(settings)
    expenses = db.list_expenses(user.user_id)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["date", "vendor", "category", "total_amount", "currency", "is_manual", "needs_review", "items"]
    )
    for exp in expenses:
        items_summary = "; ".join(f"{it.name} ({it.line_total})" for it in exp.items)
        writer.writerow(
            [
                exp.purchase_date.isoformat(),
                _safe_csv_cell(exp.vendor),
                _safe_csv_cell(exp.category),
                str(exp.total_amount),
                exp.currency,
                str(exp.is_manual).lower(),
                str(exp.needs_review).lower(),
                _safe_csv_cell(items_summary),
            ]
        )

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="receipt-budget-expenses.csv"'},
    )


@router.delete("/api/account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Permanently delete all user rows, stored receipt files, and auth account."""
    db = get_db(settings)
    storage_paths = db.delete_user_data(user.user_id)

    for path in storage_paths:
        await receipt_storage.delete(path, settings=settings)

    if settings.is_supabase_configured and settings.supabase_service_role_key:
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.delete(
                f"{settings.supabase_url}/auth/v1/admin/users/{user.user_id}",
                headers={
                    "Authorization": f"Bearer {settings.supabase_service_role_key}",
                    "apikey": settings.supabase_service_role_key,
                },
            )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
