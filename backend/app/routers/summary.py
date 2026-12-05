"""Monthly spending summary endpoint (SQL totals, 6-month trend, and tip)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query

from backend.app.auth import get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import UserContext
from backend.app.services.ai_assistant import generate_monthly_tip

router = APIRouter(tags=["summary"])


def last_n_months(anchor_month: str, n: int = 6) -> list[str]:
    """Return `n` YYYY-MM strings ending with `anchor_month`, oldest first."""
    year_s, month_s = anchor_month.split("-")
    year = int(year_s)
    month = int(month_s)
    months: list[str] = []
    for _ in range(n):
        months.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()
    return months


@router.get("/api/summary")
async def get_summary(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return SQL-computed monthly totals by category, 6-month trend, and a friendly tip."""
    target_month = month or date.today().strftime("%Y-%m")
    db = get_db(settings)
    profile = db.ensure_profile_and_defaults(user.user_id, user.email)

    by_category = db.get_monthly_totals(user.user_id, target_month)
    total_spent = sum((Decimal(str(row["total"])) for row in by_category), Decimal("0.00"))
    trend_months = last_n_months(target_month, 6)
    trend = db.get_monthly_trend(user.user_id, trend_months)

    tip = await generate_monthly_tip(by_category, profile.currency, settings=settings)

    return {
        "month": target_month,
        "currency": profile.currency,
        "total_spent": str(total_spent.quantize(Decimal("0.01"))),
        "by_category": [
            {"category": row["category"], "total": str(Decimal(str(row["total"])).quantize(Decimal("0.01")))}
            for row in by_category
        ],
        "trend": [
            {"month": row["month"], "total": str(Decimal(str(row["total"])).quantize(Decimal("0.01")))}
            for row in trend
        ],
        "tip": tip,
    }
