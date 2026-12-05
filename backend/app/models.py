"""Pydantic domain and API schemas for Receipt Budget."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "Groceries",
    "Dining",
    "Transport",
    "Utilities",
    "Shopping",
    "Health",
    "Entertainment",
    "Other",
)


class UserContext(BaseModel):
    """Authenticated user identity extracted from JWT."""

    user_id: UUID
    email: str | None = None


class AuthCredentials(BaseModel):
    """Email/password credentials for signup or login."""

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=6, max_length=128)


class AuthSession(BaseModel):
    """Session returned after signup or login."""

    access_token: str
    token_type: str = "bearer"
    user_id: UUID
    email: str


class ProfileOut(BaseModel):
    """User preferences and privacy settings."""

    id: UUID
    email: str | None = None
    keep_receipt_image: bool = False
    country_code: str = "US"
    currency: str = "USD"
    created_at: datetime


class ProfileUpdate(BaseModel):
    """Updatable user profile settings."""

    keep_receipt_image: bool | None = None
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)

    @field_validator("country_code", "currency")
    @classmethod
    def uppercase_codes(cls, v: str | None) -> str | None:
        return v.upper() if v is not None else None


class CategoryOut(BaseModel):
    """Spending category."""

    id: UUID
    user_id: UUID
    name: str
    is_default: bool = False
    created_at: datetime


class CategoryCreate(BaseModel):
    """Create a custom category."""

    name: str = Field(min_length=1, max_length=40)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Category name cannot be empty.")
        return cleaned


class CategoryUpdate(BaseModel):
    """Rename an existing category."""

    name: str = Field(min_length=1, max_length=40)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Category name cannot be empty.")
        return cleaned


class ExtractedLineItem(BaseModel):
    """Single line item extracted from a receipt."""

    name: str = Field(min_length=1, max_length=200)
    quantity: Decimal = Field(default=Decimal("1"), ge=0)
    unit_price: Decimal = Field(default=Decimal("0"), ge=0)
    line_total: Decimal = Field(default=Decimal("0"), ge=0)


class ReceiptExtraction(BaseModel):
    """Validated JSON structure returned by Gemini Vision."""

    vendor: str = Field(min_length=1, max_length=200)
    purchase_date: date | None = None
    currency: str = Field(default="USD", min_length=3, max_length=3)
    total_amount: Decimal = Field(ge=0)
    category: str = Field(default="Other", min_length=1, max_length=40)
    items: list[ExtractedLineItem] = Field(default_factory=list)
    low_confidence_fields: list[str] = Field(default_factory=list)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        return v.strip().upper()


class ReceiptDraft(BaseModel):
    """Draft presented to the user for review before saving."""

    vendor: str
    purchase_date: date
    currency: str
    total_amount: Decimal
    category: str
    items: list[ExtractedLineItem] = Field(default_factory=list)
    low_confidence_fields: list[str] = Field(default_factory=list)
    needs_review: bool = False
    is_duplicate: bool = False
    image_url: str | None = None


class ReceiptOut(BaseModel):
    """Receipt processing status and optional extracted draft."""

    id: UUID
    user_id: UUID
    status: Literal["processing", "ready", "failed"]
    error_message: str | None = None
    draft: ReceiptDraft | None = None
    created_at: datetime


class ExpenseItemIn(BaseModel):
    """Line item input when confirming or creating an expense."""

    name: str = Field(min_length=1, max_length=200)
    quantity: Decimal = Field(default=Decimal("1"), ge=0)
    unit_price: Decimal = Field(default=Decimal("0"), ge=0)
    line_total: Decimal = Field(default=Decimal("0"), ge=0)


class ExpenseItemOut(ExpenseItemIn):
    """Persisted line item."""

    id: UUID
    expense_id: UUID


class ExpenseCreate(BaseModel):
    """Payload for confirming a receipt or creating a manual expense."""

    vendor: str = Field(min_length=1, max_length=200)
    purchase_date: date
    currency: str = Field(default="USD", min_length=3, max_length=3)
    total_amount: Decimal = Field(ge=0)
    category: str = Field(min_length=1, max_length=40)
    needs_review: bool = False
    items: list[ExpenseItemIn] = Field(default_factory=list)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        return v.strip().upper()


class ExpenseUpdate(BaseModel):
    """Partial update for an existing expense."""

    vendor: str | None = Field(default=None, min_length=1, max_length=200)
    purchase_date: date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    total_amount: Decimal | None = Field(default=None, ge=0)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    needs_review: bool | None = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str | None) -> str | None:
        return v.strip().upper() if v is not None else None


class ExpenseOut(BaseModel):
    """Saved expense returned by API."""

    id: UUID
    user_id: UUID
    receipt_id: UUID | None = None
    vendor: str
    purchase_date: date
    currency: str
    total_amount: Decimal
    category: str
    needs_review: bool
    is_manual: bool
    created_at: datetime
    items: list[ExpenseItemOut] = Field(default_factory=list)
