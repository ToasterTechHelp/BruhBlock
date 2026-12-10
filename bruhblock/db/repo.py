"""Database reads and writes used by services."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import time
from collections.abc import Iterable

from bruhblock import config
from bruhblock.core.grouping import ReviewMessage, SubscriptionKey
from bruhblock.core.keep import KeepRule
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


def refresh_unread(conn: sqlite3.Connection, read_ids: set[str], since_ms: int) -> int:
    """Set the UNREAD label on cached messages received since `since_ms` from a fresh
    list of read IDs. Returns how many rows changed."""
    updates = []
    for msg_id, labels in conn.execute(
        "SELECT id, labels FROM messages WHERE internal_date >= ?", (since_ms,)
    ):
        current = _split_list(labels)
        unread = msg_id not in read_ids
        if ("UNREAD" in current) != unread:
            wanted = [l for l in current if l != "UNREAD"] + (["UNREAD"] if unread else [])
            updates.append((",".join(wanted), msg_id))
    conn.executemany("UPDATE messages SET labels = ? WHERE id = ?", updates)
    conn.commit()
    return len(updates)


def prune_missing(conn: sqlite3.Connection, listed_ids: set[str], since_ms: int) -> int:
    """Drop cached messages received since `since_ms` that a full listing no longer
    returns (deleted, trashed or marked spam since they were cached)."""
    gone = [
        (r[0],)
        for r in conn.execute("SELECT id FROM messages WHERE internal_date >= ?", (since_ms,))
        if r[0] not in listed_ids
    ]
    conn.executemany("DELETE FROM messages WHERE id = ?", gone)
    conn.commit()
    return len(gone)


def newest_message_date(conn: sqlite3.Connection) -> int | None:
    """ms since epoch of the newest cached message, or None if there are none."""
    return conn.execute("SELECT max(internal_date) FROM messages").fetchone()[0]


# Mail BruhBlock trashed keeps its cached row (labelled TRASH) until a full scan
# listing drops it, so Undo can put the label back off without a re-scan.
_IN_TRASH = "(',' || coalesce(labels, '') || ',') LIKE '%,TRASH,%'"


# Header-derived columns without raw_headers (the largest, needed only for re-parsing).
_RECORD_COLUMNS = [c for c in _COLUMNS if c != "raw_headers"]


def _records(conn: sqlite3.Connection, column: str, values: Iterable[str]) -> list[MessageRecord]:
    """Cached messages whose `column` is one of `values` (raw_headers left empty)."""
    records = []
    for chunk in chunks(sorted(set(values)), 500):  # stay under SQLite's variable limit
        rows = conn.execute(
            f"SELECT {', '.join(_RECORD_COLUMNS)} FROM messages WHERE {column} IN ({', '.join('?' * len(chunk))})",
            chunk,
        )
        records.extend(_record(r) for r in rows)
    return records


def message_records(conn: sqlite3.Connection, senders: Iterable[str]) -> list[MessageRecord]:
    """Every cached email from these exact sender addresses, trashed ones included
    (a trashed email's unsubscribe link still works)."""
    return _records(conn, "from_addr", senders)


def _record(r: tuple) -> MessageRecord:
    d = dict(zip(_RECORD_COLUMNS, r))
    return MessageRecord(
        id=d["id"], thread_id=d["thread_id"], internal_date=d["internal_date"] or 0,
        from_name=d["from_name"] or "", from_addr=d["from_addr"] or "",
        from_domain=d["from_domain"] or "", recipients=_split_list(d["recipients"]),
        list_unsub=d["list_unsub"] or "", one_click=bool(d["one_click"]),
        labels=_split_list(d["labels"]), subject=d["subject"] or "", list_id=d["list_id"] or "",
        auth_results=d["auth_results"] or "", raw_headers="",
        parse_version=d["schema"] or 0,
    )


def cached_records(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, MessageRecord]:
    return {r.id: r for r in _records(conn, "id", ids)}


def set_trashed(conn: sqlite3.Connection, ids: Iterable[str], trashed: bool) -> None:
    """Add or remove the TRASH label on cached rows (after trashing or undoing)."""
    updates = []
    for chunk_ids in chunks(list(ids), 500):
        rows = conn.execute(
            f"SELECT id, labels FROM messages WHERE id IN ({', '.join('?' * len(chunk_ids))})", chunk_ids
        )
        for msg_id, labels in rows:
            wanted = [l for l in _split_list(labels) if l != "TRASH"] + (["TRASH"] if trashed else [])
            updates.append((",".join(wanted), msg_id))
    conn.executemany("UPDATE messages SET labels = ? WHERE id = ?", updates)
    conn.commit()


def chunks(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _split_list(text: str | None) -> tuple[str, ...]:
    """Reverse of the comma-joining in _message_row."""
    return tuple(filter(None, (text or "").split(",")))


def review_messages(conn: sqlite3.Connection, domain: str | None = None) -> list[ReviewMessage]:
    """Messages for the review page: all of them, or one company's (registrable domain)."""
    sql = (
        "SELECT id, internal_date, from_name, from_addr, from_domain, recipients, labels, "
        "one_click, list_unsub, list_id, subject FROM messages WHERE from_addr != '' "
        "AND NOT " + _IN_TRASH
    )
    rows = conn.execute(sql + " AND from_domain = ?", (domain,)) if domain else conn.execute(sql)
    return [
        ReviewMessage(
            id=r[0],
            internal_date=r[1] or 0,
            from_name=r[2] or "",
            from_addr=r[3] or "",
            from_domain=r[4] or "",
            recipients=_split_list(r[5]),
            labels=_split_list(r[6]),
            one_click=bool(r[7]),
            has_unsub=bool(r[8]),
            list_id=r[9] or "",
            subject=r[10] or "",
        )
        for r in rows
    ]


def recipient_lists(conn: sqlite3.Connection) -> list[list[str]]:
    return [list(_split_list(r[0])) for r in conn.execute("SELECT recipients FROM messages")]


# ---------------------------------------------------------------- meta


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


# ---------------------------------------------------------------- keep rules


def keep_rules(conn: sqlite3.Connection) -> list[KeepRule]:
    return [
        KeepRule(level=r[1], value=r[2], note=r[3], id=r[0])
        for r in conn.execute("SELECT id, level, value, note FROM keep_rules ORDER BY level, value")
    ]


def add_keep_rule(conn: sqlite3.Connection, level: str, value: str, note: str = "") -> None:
    conn.execute(
        "INSERT INTO keep_rules (level, value, note, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(level, value) DO UPDATE SET note = CASE WHEN excluded.note != '' "
        "THEN excluded.note ELSE keep_rules.note END",
        (level, value, note, int(time.time())),
    )
    conn.commit()


def delete_keep_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    conn.execute("DELETE FROM keep_rules WHERE id = ?", (rule_id,))
    conn.commit()


# ---------------------------------------------------------------- decisions


def later_decisions(conn: sqlite3.Connection) -> dict[str, str]:
    """company -> until date (YYYY-MM-DD)."""
    return dict(conn.execute("SELECT company, until FROM decisions WHERE state = 'later'"))


def set_later(conn: sqlite3.Connection, company: str, until: str) -> None:
    conn.execute(
        "INSERT INTO decisions (company, state, until, updated_at) VALUES (?, 'later', ?, ?) "
        "ON CONFLICT(company) DO UPDATE SET state = 'later', until = excluded.until, "
        "updated_at = excluded.updated_at",
        (company, until, int(time.time())),
    )
    conn.commit()


def clear_decision(conn: sqlite3.Connection, company: str) -> None:
    conn.execute("DELETE FROM decisions WHERE company = ?", (company,))
    conn.commit()


# ---------------------------------------------------------------- subscriptions


def unmark(conn: sqlite3.Connection, keys: Iterable[SubscriptionKey]) -> None:
    conn.executemany(
        "UPDATE subscriptions SET marked = 0, updated_at = ? WHERE sender = ? AND alias = ? AND list_id = ?",
        [(int(time.time()), k.sender, k.alias, k.list_id) for k in keys],
    )
    conn.commit()


def marked_subscriptions(conn: sqlite3.Connection) -> set[SubscriptionKey]:
    return {
        SubscriptionKey(*r)
        for r in conn.execute("SELECT sender, alias, list_id FROM subscriptions WHERE marked = 1")
    }


def set_marked(
    conn: sqlite3.Connection, company: str, keys: Iterable[SubscriptionKey], marked: bool
) -> None:
    now = int(time.time())
    conn.executemany(
        "INSERT INTO subscriptions (company, sender, alias, list_id, marked, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(sender, alias, list_id) DO UPDATE SET "
        "marked = excluded.marked, updated_at = excluded.updated_at",
        [(company, k.sender, k.alias, k.list_id, int(marked), now) for k in keys],
    )
    conn.commit()


HANDLED = ("sent", "covered")  # unsubscribe states that need nothing more


@dataclasses.dataclass(frozen=True)
class SubscriptionRow:
    id: int
    company: str
    key: SubscriptionKey
    marked: bool
    unsub_state: str
    unsub_detail: str
    unsub_at: int | None


_SUB_SELECT = (
    "SELECT id, company, sender, alias, list_id, marked, unsub_state, unsub_detail, unsub_at "
    "FROM subscriptions"
)


def _sub_row(r: tuple) -> SubscriptionRow:
    return SubscriptionRow(r[0], r[1], SubscriptionKey(r[2], r[3], r[4]), bool(r[5]), r[6], r[7], r[8])


def subscription_rows(
    conn: sqlite3.Connection, *, ids: Iterable[int] | None = None, marked: bool = False,
    acted_on: bool = False,
) -> list[SubscriptionRow]:
    """Subscriptions by id, or the ticked ones, or those with an unsubscribe result."""
    if ids is not None:
        ids = list(ids)
        rows = [r for chunk in chunks(ids, 500) for r in conn.execute(
            f"{_SUB_SELECT} WHERE id IN ({', '.join('?' * len(chunk))})", chunk)]
    elif marked:
        rows = conn.execute(f"{_SUB_SELECT} WHERE marked = 1")
    elif acted_on:
        rows = conn.execute(f"{_SUB_SELECT} WHERE unsub_state != ''")
    else:
        rows = conn.execute(_SUB_SELECT)
    return sorted((_sub_row(r) for r in rows), key=lambda s: (s.company, s.key.sender, s.key.alias, s.key.list_id))


def unsubscribe_states(conn: sqlite3.Connection) -> dict[SubscriptionKey, SubscriptionRow]:
    return {s.key: s for s in subscription_rows(conn, acted_on=True)}


def set_unsubscribe_result(
    conn: sqlite3.Connection, sub_id: int, state: str, detail: str, *, url: str = "",
    message_id: str = "", job_id: int | None = None,
) -> None:
    conn.execute(
        "UPDATE subscriptions SET unsub_state = ?, unsub_detail = ?, unsub_at = ?, unsub_url = ?, "
        "unsub_message = ?, unsub_job = ?, marked = 0, updated_at = ? WHERE id = ?",
        (state, detail, int(time.time()), url, message_id, job_id, int(time.time()), sub_id),
    )
    conn.commit()


# ---------------------------------------------------------------- sent folder


def sent_message_ids(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT id FROM sent_messages")}


def newest_sent_date(conn: sqlite3.Connection) -> int | None:
    return conn.execute("SELECT max(internal_date) FROM sent_messages").fetchone()[0]


def save_sent(conn: sqlite3.Connection, items: Iterable[tuple[str, int, Iterable[str]]]) -> int:
    """Record sent messages (id, internal_date, recipients). Each message counts once."""
    saved = 0
    with conn:  # one transaction: a message and its recipient counts go in together
        for msg_id, date, recipients in items:
            cur = conn.execute(
                "INSERT OR IGNORE INTO sent_messages (id, internal_date) VALUES (?, ?)", (msg_id, date)
            )
            if cur.rowcount == 0:
                continue  # already counted
            saved += 1
            for address in set(recipients):
                conn.execute(
                    "INSERT INTO sent_recipients (address, count, last_date) VALUES (?, 1, ?) "
                    "ON CONFLICT(address) DO UPDATE SET count = count + 1, "
                    "last_date = max(coalesce(last_date, 0), excluded.last_date)",
                    (address, date),
                )
    return saved


def written_to_addresses(conn: sqlite3.Connection) -> frozenset[str]:
    return frozenset(r[0] for r in conn.execute("SELECT address FROM sent_recipients"))


# ---------------------------------------------------------------- jobs


@dataclasses.dataclass
class JobRow:
    id: int
    kind: str
    state: str
    done: int
    total: int
    detail: str
    error: str
    created_at: int
    finished_at: int | None
    params: dict = dataclasses.field(default_factory=dict)


_JOB_SELECT = "SELECT id, kind, state, done, total, detail, error, created_at, finished_at, params FROM jobs"


def _job_row(r: tuple) -> JobRow:
    return JobRow(*r[:9], params=json.loads(r[9] or "{}"))


def create_job(conn: sqlite3.Connection, kind: str, params: dict | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO jobs (kind, state, created_at, params) VALUES (?, 'queued', ?, ?)",
        (kind, int(time.time()), json.dumps(params or {})),
    )
    conn.commit()
    return cur.lastrowid


def get_job(conn: sqlite3.Connection, job_id: int) -> JobRow | None:
    row = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (job_id,)).fetchone()
    return _job_row(row) if row else None


def jobs_of_kind(conn: sqlite3.Connection, kinds: Iterable[str], limit: int = 50) -> list[JobRow]:
    kinds = list(kinds)
    rows = conn.execute(
        f"{_JOB_SELECT} WHERE kind IN ({', '.join('?' * len(kinds))}) ORDER BY id DESC LIMIT ?",
        (*kinds, limit),
    )
    return [_job_row(r) for r in rows]


def update_job(conn: sqlite3.Connection, job_id: int, **fields) -> None:
    if fields.get("state") in ("done", "failed", "interrupted"):
        fields.setdefault("finished_at", int(time.time()))
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    conn.execute(f"UPDATE jobs SET {assignments} WHERE id = :id", {**fields, "id": job_id})
    conn.commit()


def latest_jobs(conn: sqlite3.Connection) -> dict[str, JobRow]:
    """Newest job of each kind."""
    rows = conn.execute(f"{_JOB_SELECT} WHERE id IN (SELECT max(id) FROM jobs GROUP BY kind)")
    return {r[1]: _job_row(r) for r in rows}


def mark_unfinished_jobs_interrupted(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "UPDATE jobs SET state = 'interrupted', finished_at = ? WHERE state IN ('queued', 'running')",
        (int(time.time()),),
    )
    conn.commit()
    return cur.rowcount


# ---------------------------------------------------------------- job items


@dataclasses.dataclass(frozen=True)
class JobItem:
    id: int
    job_id: int
    kind: str
    ref: str
    state: str
    detail: str


def add_items(conn: sqlite3.Connection, job_id: int, kind: str,
              items: Iterable[tuple[str, str, str]]) -> None:
    """Add (ref, state, detail) items. An item already there is left as it is."""
    now = int(time.time())
    conn.executemany(
        "INSERT OR IGNORE INTO job_items (job_id, kind, ref, state, detail, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(job_id, kind, ref, state, detail, now) for ref, state, detail in items],
    )
    conn.commit()


def job_items(conn: sqlite3.Connection, job_id: int, kind: str, states: Iterable[str] | None = None) -> list[JobItem]:
    sql = "SELECT id, job_id, kind, ref, state, detail FROM job_items WHERE job_id = ? AND kind = ?"
    args: list = [job_id, kind]
    if states is not None:
        states = list(states)
        sql += f" AND state IN ({', '.join('?' * len(states))})"
        args += states
    return [JobItem(*r) for r in conn.execute(sql + " ORDER BY id", args)]


def has_items(conn: sqlite3.Connection, job_id: int, states: Iterable[str], kind: str | None = None) -> bool:
    states = list(states)
    sql = f"SELECT 1 FROM job_items WHERE job_id = ? AND state IN ({', '.join('?' * len(states))})"
    args = [job_id, *states]
    if kind is not None:
        sql += " AND kind = ?"
        args.append(kind)
    return conn.execute(sql + " LIMIT 1", args).fetchone() is not None


def set_items(conn: sqlite3.Connection, item_ids: Iterable[int], state: str, detail: str | None = None) -> None:
    now = int(time.time())
    if detail is None:
        conn.executemany("UPDATE job_items SET state = ?, updated_at = ? WHERE id = ?",
                         [(state, now, i) for i in item_ids])
    else:
        conn.executemany("UPDATE job_items SET state = ?, detail = ?, updated_at = ? WHERE id = ?",
                         [(state, detail, now, i) for i in item_ids])
    conn.commit()


def item_counts(conn: sqlite3.Connection, job_id: int) -> dict[tuple[str, str], int]:
    """(kind, state) -> number of items."""
    rows = conn.execute(
        "SELECT kind, state, count(*) FROM job_items WHERE job_id = ? GROUP BY kind, state", (job_id,)
    )
    return {(k, s): n for k, s, n in rows}


def set_details(conn: sqlite3.Connection, details: Iterable[tuple[int, str]]) -> None:
    conn.executemany("UPDATE job_items SET detail = ? WHERE id = ?", [(d, i) for i, d in details])
    conn.commit()


def set_trash_items(conn: sqlite3.Connection, job_id: int, message_ids: Iterable[str], state: str) -> None:
    """Settle a run's trashed ('done') items after an undo: 'restored', or 'failed' if
    Gmail no longer has the message."""
    conn.executemany(
        "UPDATE job_items SET state = ?, updated_at = ? "
        "WHERE job_id = ? AND kind = 'trash' AND state = 'done' AND ref = ?",
        [(state, int(time.time()), job_id, m) for m in message_ids],
    )
    conn.commit()
