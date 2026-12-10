"""Database reads and writes used by services."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from bruhblock import config
from bruhblock.core.parsing import MessageRecord


def save_messages(conn: sqlite3.Connection, records: Iterable[MessageRecord]) -> int:
    rows = [
        (
            r.id,
            r.thread_id,
            r.internal_date,
            r.from_name,
            r.from_addr,
            r.from_domain,
            ",".join(r.recipients),
            r.list_unsub,
            int(r.one_click),
            ",".join(r.labels),
            r.subject,
            r.list_id,
            r.auth_results,
            r.parse_version,
        )
        for r in records
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO messages (id, thread_id, internal_date, from_name, from_addr,"
        " from_domain, recipients, list_unsub, one_click, labels, subject, list_id,"
        " auth_results, schema) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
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
