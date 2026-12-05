"""Milestone 6 tests: PWA manifest, app-shell-only service worker, and motion CSS checks."""

from __future__ import annotations

import json
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def test_pwa_manifest_and_app_shell_service_worker() -> None:
    manifest = json.loads((FRONTEND_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "Receipt Budget"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 1

    sw = (FRONTEND_DIR / "sw.js").read_text(encoding="utf-8")
    assert 'url.pathname.startsWith("/api/")' in sw
    assert "SHELL_ASSETS" in sw


def test_css_supports_dark_mode_safe_areas_and_reduced_motion() -> None:
    css = (FRONTEND_DIR / "styles.css").read_text(encoding="utf-8")
    assert "prefers-color-scheme: dark" in css
    assert "prefers-reduced-motion: reduce" in css
    assert "env(safe-area-inset-bottom)" in css
    assert "env(safe-area-inset-top)" in css
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    assert "cubic-bezier(0.32, 0.72, 0, 1)" in css
    assert "[hidden]" in css
