"""Keep rules: add, remove, and mirror them to data/keep.json as a readable backup."""

from __future__ import annotations

import json
import sqlite3

from bruhblock import config
from bruhblock.core.keep import KeepList, normalize
from bruhblock.db import repo
from bruhblock.services.review import ACCOUNT_KEY


def add_rule(conn: sqlite3.Connection, level: str, value: str, note: str = "") -> str:
    """Add (or re-note) a rule. Returns the normalized value; raises ValueError if invalid."""
    value = normalize(level, value)
    if level == "alias" and value == repo.get_meta(conn, ACCOUNT_KEY):
        # Every message lists your Gmail address, so this rule would keep everything.
        raise ValueError("That's your Gmail address: keeping it would keep all your mail. "
                         "Keep a company or sender instead.")
    repo.add_keep_rule(conn, level, value, note.strip())
    unmark_kept(conn)
    write_mirror(conn)
    return value


def unmark_kept(conn: sqlite3.Connection) -> int:
    """Clear unsubscribe choices that a keep rule now covers (keep always wins)."""
    keep = KeepList(repo.keep_rules(conn))
    kept = [
        (company, key)
        for company, key in repo.marked_subscriptions_by_company(conn)
        if keep.is_kept(key.sender, company, [key.alias] if key.alias else [])
    ]
    for company, key in kept:
        repo.set_marked(conn, company, key, False)
    return len(kept)


def remove_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    repo.delete_keep_rule(conn, rule_id)
    write_mirror(conn)


def write_mirror(conn: sqlite3.Connection) -> None:
    rules = [{"level": r.level, "value": r.value, "note": r.note} for r in repo.keep_rules(conn)]
    config.KEEP_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = config.KEEP_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"keep_rules": rules}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(config.KEEP_FILE)  # never leave a half-written backup
