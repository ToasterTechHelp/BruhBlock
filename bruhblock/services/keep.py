"""Keep rules: add, remove, and mirror them to data/keep.json as a readable backup."""

from __future__ import annotations

import json
import sqlite3

from bruhblock import config
from bruhblock.core.addresses import on_most_messages
from bruhblock.core.keep import normalize
from bruhblock.db import repo
from bruhblock.services import review


def add_rule(conn: sqlite3.Connection, level: str, value: str, note: str = "") -> str:
    """Add (or re-note) a rule. Returns the normalized value; raises ValueError if invalid."""
    value = normalize(level, value)
    if level == "alias" and _is_main_address(conn, value):
        # Every message lists your Gmail address, so this rule would keep everything.
        raise ValueError("That's your Gmail address: keeping it would keep all your mail. "
                         "Keep a company or sender instead.")
    repo.add_keep_rule(conn, level, value, note.strip())
    review.unmark_unreviewable(conn)
    write_mirror(conn)
    return value


def _is_main_address(conn: sqlite3.Connection, address: str) -> bool:
    """Your Gmail address: the stored one, or (before you've connected) any address
    that's on most cached messages."""
    return address == review.account_email(conn) or on_most_messages(address, repo.recipient_lists(conn))


def remove_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    repo.delete_keep_rule(conn, rule_id)
    write_mirror(conn)


def write_mirror(conn: sqlite3.Connection) -> None:
    rules = [{"level": r.level, "value": r.value, "note": r.note} for r in repo.keep_rules(conn)]
    config.KEEP_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = config.KEEP_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"keep_rules": rules}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(config.KEEP_FILE)  # never leave a half-written backup
