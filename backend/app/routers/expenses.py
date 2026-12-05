"""Expense confirmation, manual entry, listing, updating, and deletion endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.app.auth import get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import ExpenseCreate, ExpenseOut, ExpenseUpdate, UserContext
from backend.app.services.embeddings import build_expense_embedding_text, generate_embedding

router = APIRouter(tags=["expenses"])


@router.post(
    "/api/receipts/{receipt_id}/confirm",
    response_model=ExpenseOut,
    status_code=status.HTTP_201_CREATED,
)
async def confirm_receipt(
    receipt_id: UUID,
    body: ExpenseCreate,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ExpenseOut:
    """Save a reviewed receipt as a confirmed expense."""
    db = get_db(settings)
    receipt = db.get_receipt(user.user_id, receipt_id)
    if not receipt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt not found.")
    emb = await generate_embedding(build_expense_embedding_text(body), settings=settings)
    return db.create_expense(
        user_id=user.user_id,
        data=body,
        receipt_id=receipt_id,
        is_manual=False,
        embedding=emb,
    )


@router.post("/api/expenses", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
async def create_manual_expense(
    body: ExpenseCreate,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ExpenseOut:
    """Create a manually entered expense."""
    db = get_db(settings)
    db.ensure_profile_and_defaults(user.user_id, user.email)
    emb = await generate_embedding(build_expense_embedding_text(body), settings=settings)
    return db.create_expense(
        user_id=user.user_id,
        data=body,
        receipt_id=None,
        is_manual=True,
        embedding=emb,
    )


@router.get("/api/expenses", response_model=list[ExpenseOut])
async def list_expenses(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    category: str | None = Query(default=None),
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> list[ExpenseOut]:
    """List expenses for the authenticated user, optionally filtered by month and category."""
    db = get_db(settings)
    return db.list_expenses(user.user_id, month=month, category=category)


@router.patch("/api/expenses/{expense_id}", response_model=ExpenseOut)
async def update_expense(
    expense_id: UUID,
    patch: ExpenseUpdate,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ExpenseOut:
    """Update an existing expense."""
    db = get_db(settings)
    updated = db.update_expense(user.user_id, expense_id, patch)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    return updated


@router.delete("/api/expenses/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense(
    expense_id: UUID,
    user: UserContext = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Delete an expense."""
    db = get_db(settings)
    if not db.delete_expense(user.user_id, expense_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
