"""Shared route helpers."""

from __future__ import annotations

from collections.abc import Iterator

from bruhblock.db import connection


def db() -> Iterator:
    conn = connection.connect(run_migrations=False)
    try:
        yield conn
    finally:
        conn.close()
