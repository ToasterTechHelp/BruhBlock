"""Shared route helpers."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from fastapi.responses import HTMLResponse

from bruhblock.db import connection


def db() -> Iterator:
    conn = connection.connect(run_migrations=False)
    try:
        yield conn
    finally:
        conn.close()


def render(request: Request, name: str, **context) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request, name, context)
