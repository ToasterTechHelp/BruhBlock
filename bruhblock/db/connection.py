"""Open the database and apply numbered migrations.

Migrations are `NNN_name.sql` files in ./migrations. The highest applied number
is stored in SQLite's `user_version`. Each migration runs in one transaction,
so a failure leaves the database at the previous version.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from bruhblock import config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{3})_[\w-]+\.sql$")


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrations(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    found = []
    for path in directory.iterdir():
        if m := _NAME.match(path.name):
            found.append((int(m.group(1)), path))
    found.sort()
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise RuntimeError(f"Migrations must be numbered 001, 002, ... without gaps: {numbers}")
    return found


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    current = schema_version(conn)
    for number, path in migrations(directory):
        if number <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        # BEGIN/COMMIT inside the script makes schema change + version bump atomic.
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
        current = number
    return current


def connect() -> sqlite3.Connection:
    config.DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_FILE)
    conn.execute("PRAGMA journal_mode = WAL")  # lets the web page read while jobs write
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn
