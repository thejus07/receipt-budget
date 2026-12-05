"""Shared pytest fixtures for Receipt Budget."""

from __future__ import annotations

import os
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

os.environ["APP_ENV"] = "test"
os.environ["APP_SECRET_KEY"] = "test-secret-key-at-least-32-chars-long"
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_ANON_KEY"] = ""
os.environ["SUPABASE_JWT_SECRET"] = ""

from backend.app.config import get_settings
from backend.app.db import InMemoryDatabase, reset_db_for_tests
from backend.app.main import create_app


@pytest.fixture()
def db() -> InMemoryDatabase:
    get_settings.cache_clear()
    return reset_db_for_tests()


@pytest.fixture()
def client(db: InMemoryDatabase) -> Iterator[TestClient]:
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
