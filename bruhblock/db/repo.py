"""Database reads and writes used by services."""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterable

from bruhblock import config
from bruhblock.core.parsing import MessageRecord


def _message_row(r: MessageRecord) -> dict:
    row = dataclasses.asdict(r)
    row["recipients"] = ",".join(r.recipients)
    row["labels"] = ",".join(r.labels)
    row["one_click"] = int(r.one_click)
    row["schema"] = row.pop("parse_version")
    return row


_COLUMNS = [f.name for f in dataclasses.fields(MessageRecord) if f.name != "parse_version"] + ["schema"]
_INSERT = (
    f"INSERT OR REPLACE INTO messages ({', '.join(_COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in _COLUMNS)})"
)


def save_messages(conn: sqlite3.Connection, records: Iterable[MessageRecord]) -> int:
    rows = [_message_row(r) for r in records]
    conn.executemany(_INSERT, rows)
    conn.commit()  # commit per batch so an interrupted scan loses nothing
    return len(rows)


def current_message_ids(conn: sqlite3.Connection) -> set[str]:
    """IDs already cached with the current parse version (older ones get re-fetched)."""
    return {
        r[0]
        for r in conn.execute(
            "SELECT id FROM messages WHERE schema >= ?", (config.PARSE_VERSION,)
        )
    }


def count_messages(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM messages").fetchone()[0]
