"""Natural-language spending question endpoint."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.app.auth import get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import ExpenseOut, UserContext
from backend.app.rate_limit import rate_limiter
from backend.app.services.ai_assistant import answer_spending_question, parse_question_filters
from backend.app.services.embeddings import generate_embedding

router = APIRouter(tags=["ask"])


class AskRequest(BaseModel):
    """User's natural-language spending question."""

    question: str = Field(min_length=2, max_length=300)


class AskResponse(BaseModel):
    """Grounded answer with matching expenses and SQL total."""

    answer: str
    total_amount: Decimal
    currency: str
    expenses: list[ExpenseOut]


@router.post("/api/ask", response_model=AskResponse)
async def ask_question(
    body: AskRequest,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    """Answer a spending question using SQL filters + pgvector fuzzy matching + Claude."""
    rate_limiter.check_and_record(user.user_id, "ai", limit=settings.rate_limit_ai_per_hour)

    db = get_db(settings)
    profile = db.ensure_profile_and_defaults(user.user_id, user.email)

    # 1. Parse time range and filters
    filters = await parse_question_filters(body.question, settings=settings)

    # 2. Exact SQL filter query
    rows = db.list_expenses(
        user.user_id,
        category=filters.category,
        start_date=filters.start_date,
        end_date=filters.end_date,
        vendor=filters.vendor,
    )

    # 3. Use pgvector similarity only for fuzzy matches when exact SQL found nothing
    if not rows and filters.fuzzy_query:
        query_emb = await generate_embedding(filters.fuzzy_query, settings=settings)
        if query_emb:
            rows = db.vector_search_expenses(
                user.user_id,
                query_embedding=query_emb,
                start_date=filters.start_date,
                end_date=filters.end_date,
            )

    total = sum((Decimal(str(r.total_amount)) for r in rows), Decimal("0.00")).quantize(
        Decimal("0.01")
    )

    # 4. Grounded short answer from retrieved rows only
    answer = await answer_spending_question(
        body.question, rows, profile.currency, settings=settings
    )
    return AskResponse(
        answer=answer,
        total_amount=total,
        currency=profile.currency,
        expenses=rows,
    )
