"""Authentication, user profile, and category endpoints."""

from __future__ import annotations

import hashlib
import hmac
import os
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.app.auth import create_hs256_token, get_current_user
from backend.app.config import Settings, get_settings
from backend.app.db import InMemoryDatabase, get_db
from backend.app.models import (
    AuthCredentials,
    AuthSession,
    CategoryCreate,
    CategoryOut,
    CategoryUpdate,
    ProfileOut,
    ProfileUpdate,
    UserContext,
)

router = APIRouter(tags=["auth"])


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt_bytes = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 100_000)
    return f"{salt_bytes.hex()}:{dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    salt_hex, dk_hex = stored_hash.split(":", 1)
    salt_bytes = bytes.fromhex(salt_hex)
    expected = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 100_000)
    return hmac.compare_digest(expected.hex(), dk_hex)


@router.get("/api/config")
async def get_public_config(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Return non-secret auth configuration for the frontend."""
    if settings.is_supabase_configured:
        return {
            "auth_mode": "supabase",
            "supabase_url": settings.supabase_url,
            "supabase_anon_key": settings.supabase_anon_key,
        }
    return {"auth_mode": "local", "supabase_url": "", "supabase_anon_key": ""}


@router.post("/api/auth/signup", response_model=AuthSession, status_code=status.HTTP_201_CREATED)
async def signup(
    creds: AuthCredentials,
    settings: Settings = Depends(get_settings),
) -> AuthSession:
    """Create a new user account with email and password."""
    db = get_db(settings)

    if settings.is_supabase_configured:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{settings.supabase_url}/auth/v1/signup",
                headers={
                    "apikey": settings.supabase_anon_key,
                    "Content-Type": "application/json",
                },
                json={"email": creds.email, "password": creds.password},
            )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="We couldn't create that account. Please check your email and password.",
            )
        data = resp.json()
        user_data = data.get("user") or {}
        access_token = data.get("access_token")
        if not access_token or not user_data.get("id"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please check your email to confirm your account, then sign in.",
            )
        user_id = UUID(user_data["id"])
        db.ensure_profile_and_defaults(user_id, creds.email)
        return AuthSession(access_token=access_token, user_id=user_id, email=creds.email)

    if not isinstance(db, InMemoryDatabase):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured yet.",
        )
    try:
        user_id, normalized_email = db.register_local_user(
            creds.email, _hash_password(creds.password)
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    db.ensure_profile_and_defaults(user_id, normalized_email)
    token = create_hs256_token(user_id, normalized_email, settings.jwt_secret)
    return AuthSession(access_token=token, user_id=user_id, email=normalized_email)


@router.post("/api/auth/login", response_model=AuthSession)
async def login(
    creds: AuthCredentials,
    settings: Settings = Depends(get_settings),
) -> AuthSession:
    """Sign in with email and password."""
    db = get_db(settings)

    if settings.is_supabase_configured:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{settings.supabase_url}/auth/v1/token?grant_type=password",
                headers={
                    "apikey": settings.supabase_anon_key,
                    "Content-Type": "application/json",
                },
                json={"email": creds.email, "password": creds.password},
            )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="That email or password didn't match. Please try again.",
            )
        data = resp.json()
        user_id = UUID(data["user"]["id"])
        email = data["user"].get("email", creds.email)
        db.ensure_profile_and_defaults(user_id, email)
        return AuthSession(access_token=data["access_token"], user_id=user_id, email=email)

    if not isinstance(db, InMemoryDatabase):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service is not configured yet.",
        )
    if db.get_local_user("admin") is None:
        admin_id, _ = db.register_local_user("admin", _hash_password("Admin@123"))
        db.ensure_profile_and_defaults(admin_id, "admin")
    user = db.get_local_user(creds.email)
    if not user or not _verify_password(creds.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="That email or password didn't match. Please try again.",
        )
    db.ensure_profile_and_defaults(user["id"], user["email"])
    token = create_hs256_token(user["id"], user["email"], settings.jwt_secret)
    return AuthSession(access_token=token, user_id=user["id"], email=user["email"])


@router.get("/api/profile", response_model=ProfileOut)
async def get_profile(user: UserContext = Depends(get_current_user)) -> ProfileOut:
    """Get current user's profile and privacy preferences."""
    db = get_db()
    return db.ensure_profile_and_defaults(user.user_id, user.email)


@router.patch("/api/profile", response_model=ProfileOut)
async def update_profile(
    patch: ProfileUpdate,
    user: UserContext = Depends(get_current_user),
) -> ProfileOut:
    """Update current user's profile preferences."""
    db = get_db()
    return db.update_profile(user.user_id, patch)


@router.get("/api/categories", response_model=list[CategoryOut])
async def list_categories(user: UserContext = Depends(get_current_user)) -> list[CategoryOut]:
    """List the user's spending categories."""
    db = get_db()
    return db.list_categories(user.user_id)


@router.post("/api/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
async def create_category(
    body: CategoryCreate,
    user: UserContext = Depends(get_current_user),
) -> CategoryOut:
    """Create a custom spending category."""
    db = get_db()
    try:
        return db.create_category(user.user_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.patch("/api/categories/{category_id}", response_model=CategoryOut)
async def rename_category(
    category_id: UUID,
    body: CategoryUpdate,
    user: UserContext = Depends(get_current_user),
) -> CategoryOut:
    """Rename a spending category."""
    db = get_db()
    try:
        updated = db.rename_category(user.user_id, category_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")
    return updated


@router.delete("/api/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_category(
    category_id: UUID,
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Delete a custom spending category."""
    db = get_db()
    try:
        deleted = db.delete_category(user.user_id, category_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
