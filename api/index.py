"""Vercel serverless entrypoint for Receipt Budget FastAPI app."""

from backend.app.main import app

__all__ = ["app"]
