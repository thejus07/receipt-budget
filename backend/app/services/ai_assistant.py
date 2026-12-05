"""LangChain + Claude services for monthly spending tips and natural-language Q&A."""

from __future__ import annotations

import calendar
import json
import logging
import re
from datetime import date
from decimal import Decimal
from typing import Any, Awaitable, Callable

import httpx
from pydantic import BaseModel, Field

from backend.app.config import Settings, get_settings
from backend.app.models import ExpenseOut

logger = logging.getLogger(__name__)

ClaudeCaller = Callable[[str, str, Settings], Awaitable[str]]
_claude_override: ClaudeCaller | None = None


def set_claude_caller_for_tests(caller: ClaudeCaller | None) -> None:
    """Override Claude text generation in unit/integration tests."""
    global _claude_override
    _claude_override = caller


class AskQueryFilter(BaseModel):
    """Validated structured filter parsed from a user's natural-language question."""

    start_date: date | None = None
    end_date: date | None = None
    vendor: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=60)
    fuzzy_query: str | None = Field(default=None, max_length=120)


async def default_claude_call(system_prompt: str, user_prompt: str, settings: Settings) -> str:
    """Invoke Claude via LangChain ChatAnthropic if installed, else Anthropic REST API."""
    if not settings.anthropic_api_key or settings.anthropic_api_key.startswith("your-"):
        raise RuntimeError("Anthropic API key is not configured.")

    try:
        from langchain_anthropic import ChatAnthropic
        from langchain_core.messages import HumanMessage, SystemMessage

        llm = ChatAnthropic(
            model=settings.claude_model,
            api_key=settings.anthropic_api_key,
            temperature=0.2,
            max_tokens=300,
        )
        response = await llm.ainvoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        return str(response.content)
    except ImportError:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": settings.anthropic_api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": settings.claude_model,
                    "max_tokens": 300,
                    "temperature": 0.2,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
            )
        if resp.status_code >= 400:
            logger.warning("Claude request failed with status %s", resp.status_code)
            raise RuntimeError(f"Claude API error ({resp.status_code})")
        return resp.json()["content"][0]["text"]


async def _call_claude(system_prompt: str, user_prompt: str, settings: Settings) -> str:
    if _claude_override is not None:
        return await _claude_override(system_prompt, user_prompt, settings)
    return await default_claude_call(system_prompt, user_prompt, settings)


async def generate_monthly_tip(
    by_category: list[dict[str, Any]],
    currency: str,
    settings: Settings | None = None,
) -> str:
    """Generate one short, friendly tip from aggregated category totals ONLY (no vendors/raw text)."""
    if not by_category:
        return "Add your first receipt to see your spending breakdown."

    cfg = settings or get_settings()
    summary_lines = "\n".join(
        f"- {row['category']}: {row['total']} {currency}" for row in by_category
    )
    system_prompt = (
        "You are a warm, non-judgmental personal budgeting helper. "
        "Write ONE short, friendly, plain-language tip (1-2 sentences max) based only on these "
        "monthly category totals. Never shame the user."
    )
    user_prompt = f"Monthly spending by category:\n{summary_lines}"

    try:
        tip = await _call_claude(system_prompt, user_prompt, cfg)
        return tip.strip()
    except Exception:
        top = by_category[0]
        return (
            f"Your biggest category this month is {top['category']} "
            f"({top['total']} {currency})."
        )


def _fallback_parse_question(question: str, today: date | None = None) -> AskQueryFilter:
    """Lightweight deterministic parser used when Claude is unconfigured."""
    ref = today or date.today()
    lower = question.lower()
    start_d: date | None = None
    end_d: date | None = None

    if "this month" in lower:
        last_day = calendar.monthrange(ref.year, ref.month)[1]
        start_d = date(ref.year, ref.month, 1)
        end_d = date(ref.year, ref.month, last_day)
    else:
        for idx in range(1, 13):
            m_name = calendar.month_name[idx].lower()
            if m_name in lower:
                last_day = calendar.monthrange(ref.year, idx)[1]
                start_d = date(ref.year, idx, 1)
                end_d = date(ref.year, idx, last_day)
                break

    category: str | None = None
    for cat in (
        "groceries",
        "dining",
        "transport",
        "utilities",
        "shopping",
        "health",
        "entertainment",
        "other",
    ):
        if cat in lower:
            category = cat.capitalize()
            break

    # Extract potential vendor/topic after "on " or "at "
    vendor: str | None = None
    fuzzy: str | None = None
    match = re.search(r"\b(?:on|at|from)\s+([a-z0-9'&\-\s]{2,30}?)(?:\s+in\b|\?|$)", lower)
    if match:
        term = match.group(1).strip()
        if term and term.capitalize() != category:
            vendor = term
            fuzzy = term

    return AskQueryFilter(
        start_date=start_d,
        end_date=end_d,
        vendor=vendor,
        category=category,
        fuzzy_query=fuzzy,
    )


async def parse_question_filters(
    question: str,
    settings: Settings | None = None,
    today: date | None = None,
) -> AskQueryFilter:
    """Parse a spending question into validated SQL/vector filters."""
    cfg = settings or get_settings()
    ref = today or date.today()
    system_prompt = (
        f"Today is {ref.isoformat()}. Parse the user's spending question into JSON ONLY:\n"
        '{"start_date": "YYYY-MM-DD or null", "end_date": "YYYY-MM-DD or null", '
        '"vendor": "string or null", "category": "string or null", "fuzzy_query": "string or null"}'
    )
    try:
        raw = await _call_claude(system_prompt, question, cfg)
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL)
        return AskQueryFilter.model_validate(json.loads(cleaned))
    except Exception:
        return _fallback_parse_question(question, today=ref)


async def answer_spending_question(
    question: str,
    rows: list[ExpenseOut],
    currency: str,
    settings: Settings | None = None,
) -> str:
    """Summarize retrieved expense rows into a short, grounded answer. Never invent amounts."""
    if not rows:
        return "I couldn't find any matching expenses for that question."

    cfg = settings or get_settings()
    total = sum((Decimal(str(r.total_amount)) for r in rows), Decimal("0.00")).quantize(
        Decimal("0.01")
    )
    row_lines = "\n".join(
        f"- {r.purchase_date.isoformat()}: {r.vendor} ({r.category}) = {r.total_amount} {r.currency}"
        for r in rows[:25]
    )
    system_prompt = (
        "You answer personal spending questions in 1-2 friendly, plain sentences. "
        "Use ONLY the exact retrieved expenses and exact SQL total provided below. "
        "Never invent or estimate any amounts."
    )
    user_prompt = (
        f"Question: {question}\n"
        f"Exact total across {len(rows)} matching expense(s): {total} {currency}\n"
        f"Matching expenses:\n{row_lines}"
    )
    try:
        ans = await _call_claude(system_prompt, user_prompt, cfg)
        return ans.strip()
    except Exception:
        return f"You spent {total} {currency} across {len(rows)} matching receipt(s)."
