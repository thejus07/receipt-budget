"""FastAPI application entrypoint for Receipt Budget."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.app.config import get_settings
from backend.app.routers import ask as ask_router
from backend.app.routers import auth as auth_router
from backend.app.routers import expenses as expenses_router
from backend.app.routers import privacy as privacy_router
from backend.app.routers import receipts as receipts_router
from backend.app.routers import summary as summary_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    app = FastAPI(
        title="Receipt Budget",
        version="0.1.0",
        description="Friendly receipt-scanning expense tracker.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def no_cache_shell(request, call_next):
        response = await call_next(request)
        if request.url.path in ("/", "/index.html", "/sw.js", "/app.js", "/styles.css"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router.router)
    app.include_router(receipts_router.router)
    app.include_router(expenses_router.router)
    app.include_router(summary_router.router)
    app.include_router(ask_router.router)
    app.include_router(privacy_router.router)

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()
