"""Scans: catch up on received mail, and read the Sent folder (recipients only).

Both list message IDs, skip what's already cached, and fetch headers for the
rest in paced batches. Once a full listing has nothing left to fetch, later
scans only list mail since the newest cached message (incremental).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass

from bruhblock import config
from bruhblock.core.parsing import parse_message, sent_recipients
from bruhblock.db import repo
from bruhblock.gmail.client import GmailClient
from bruhblock.gmail.pacing import AdaptivePacer

INBOX_BACKFILL_KEY = "inbox_backfill"
SENT_BACKFILL_KEY = "sent_backfill"


def require_full_listing(conn) -> None:
    """Make the next inbox scan list everything again (e.g. after mail came back
    from Trash that an incremental listing wouldn't find)."""
    repo.set_meta(conn, INBOX_BACKFILL_KEY, "")


@dataclass
class Progress:
    total: int
    done: int = 0
    gave_up: int = 0
    pace: float = 0.0
    rate_limited_batches: int = 0


@dataclass
class ScanResult:
    listed: int
    already_cached: int
    fetched: int
    gave_up: int
    incremental: bool = False
    pruned: int = 0  # cached messages no longer in Gmail, dropped


ProgressCallback = Callable[[Progress], None]
StageCallback = Callable[[str], None]


def _after(newest_ms: int, now: float) -> str:
    """Gmail `after:` term (epoch seconds) a little before the newest cached message.
    Clamped to now, so one message with a future date can't freeze listing."""
    newest_s = min(newest_ms // 1000, int(now))
    return f" after:{newest_s - config.INCREMENTAL_OVERLAP_SECONDS}"


def _incremental_since(conn: sqlite3.Connection, key: str, scope: dict, now: float) -> int | None:
    """When the last complete full listing for `scope` happened, if incremental listing
    may be used now; None means list fully.

    Full listings repeat every FULL_LISTING_DAYS: `after:` filters on the received
    date, so mail that shows up late (moved out of Spam, restored from Trash) with
    an older date is only found by a full listing.
    """
    try:
        marker = json.loads(repo.get_meta(conn, key) or "{}")
    except ValueError:
        return None
    at = marker.pop("at", None)
    if marker != scope or not isinstance(at, int):
        return None
    return at if now - at < config.FULL_LISTING_DAYS * 86400 else None


@dataclass(frozen=True)
class ScanKind:
    key: str  # meta key of the full-listing marker
    scope: dict  # settings the marker is only valid for
    query: str
    headers: list[str] | None
    listing_new: str  # stage labels
    listing_full: str
    fetching: str


def _save_received(conn: sqlite3.Connection) -> Callable[[list[dict]], None]:
    def save(messages: list[dict]) -> None:
        repo.save_messages(conn, (parse_message(m) for m in messages))

    return save


def _scan(
    client: GmailClient,
    conn: sqlite3.Connection,
    kind: ScanKind,
    *,
    newest: int | None,
    known: set[str],
    save: Callable[[list[dict]], None],
    on_progress: ProgressCallback | None,
    on_stage: StageCallback | None,
    sleep: Callable[[float], None],
    now: float,
) -> tuple[ScanResult, list[str]]:
    key, scope = kind.key, kind.scope
    since = _incremental_since(conn, key, scope, now) if newest is not None else None
    incremental = since is not None
    query = kind.query + (_after(newest, now) if incremental else "")

    if on_stage:
        on_stage(kind.listing_new if incremental else kind.listing_full)
    ids = client.list_message_ids(query)
    new_ids = [i for i in ids if i not in known]

    # Clear the marker while fetching: newest-first fetching moves the "newest cached"
    # date forward right away, so if this run stops part-way, an incremental listing
    # next time would skip the older mail not fetched yet. Set again only on a clean finish.
    repo.set_meta(conn, key, "")
    if on_stage:
        on_stage(kind.fetching)
    progress = _fetch(client, new_ids, save, headers=kind.headers, on_progress=on_progress, sleep=sleep)

    # Given-up messages would be skipped by later incremental listings: list fully again.
    if progress.gave_up == 0:
        listed_at = since if incremental else int(now)  # incremental runs keep the full listing's date
        repo.set_meta(conn, key, json.dumps({**scope, "at": listed_at}, sort_keys=True))
    return ScanResult(
        listed=len(ids),
        already_cached=len(ids) - len(new_ids),
        fetched=progress.done,
        gave_up=progress.gave_up,
        incremental=incremental,
    ), ids


def _window_start_ms(days: int, now: float) -> int:
    """Start of the scan window, a day inside it so Gmail's and our clocks can't disagree."""
    return int((now - (days - 1) * 86400) * 1000)


def catch_up(
    client: GmailClient,
    conn: sqlite3.Connection,
    days: int | None = None,
    *,
    on_progress: ProgressCallback | None = None,
    on_stage: StageCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: float | None = None,
) -> ScanResult:
    if days is None:
        days = config.DEFAULT_SCAN_DAYS
    now = time.time() if now is None else now
    kind = ScanKind(
        key=INBOX_BACKFILL_KEY,
        scope={"days": days, "parse_version": config.PARSE_VERSION},
        query=config.SCAN_QUERY.format(days=days),
        headers=None,
        listing_new="Listing new mail",
        listing_full="Listing mail (full listing)",
        fetching="Fetching headers",
    )
    result, ids = _scan(
        client, conn, kind,
        newest=repo.newest_message_date(conn),
        known=repo.current_message_ids(conn),
        save=_save_received(conn),
        on_progress=on_progress, on_stage=on_stage, sleep=sleep, now=now,
    )
    since = _window_start_ms(days, now)
    if not result.incremental:
        result.pruned = repo.prune_missing(conn, set(ids), since)
    if on_stage:
        on_stage("Checking which emails you've read")
    read = client.list_message_ids(config.READ_QUERY.format(days=days))
    repo.refresh_unread(conn, set(read), since)
    return result


def scan_sent(
    client: GmailClient,
    conn: sqlite3.Connection,
    *,
    on_progress: ProgressCallback | None = None,
    on_stage: StageCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: float | None = None,
) -> ScanResult:
    """Record who you've written to: all time on the first run, then only new sent mail."""

    def save(messages: list[dict]) -> None:
        repo.save_sent(
            conn, [(m["id"], int(m.get("internalDate", 0)), sent_recipients(m)) for m in messages]
        )

    kind = ScanKind(
        key=SENT_BACKFILL_KEY,
        scope={},
        query=config.SENT_QUERY,
        headers=config.SENT_HEADERS,
        listing_new="Listing new sent mail",
        listing_full="Listing sent mail (full listing)",
        fetching="Reading recipients",
    )
    result, _ = _scan(
        client, conn, kind,
        newest=repo.newest_sent_date(conn),
        known=repo.sent_message_ids(conn),
        save=save,
        on_progress=on_progress, on_stage=on_stage, sleep=sleep,
        now=time.time() if now is None else now,
    )
    return result


def fetch_metadata(
    client: GmailClient,
    conn: sqlite3.Connection,
    ids: list[str],
    *,
    on_progress: ProgressCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Progress:
    """Fetch and save received-mail headers in paced batches."""
    return _fetch(client, ids, _save_received(conn), on_progress=on_progress, sleep=sleep, clock=clock)


def fetch_records(
    client: GmailClient,
    ids: list[str],
    *,
    on_progress: ProgressCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list:
    """Fetch and parse received-mail headers in paced batches, without caching them.
    Messages Gmail keeps failing on are left out."""
    records = []
    _fetch(client, ids, lambda msgs: records.extend(parse_message(m) for m in msgs),
           on_progress=on_progress, sleep=sleep)
    return records


def _fetch(
    client: GmailClient,
    ids: list[str],
    save: Callable[[list[dict]], None],
    *,
    headers: list[str] | None = None,
    on_progress: ProgressCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Progress:
    """Fetch in paced batches and save each batch. Failed IDs are retried in the next batch."""
    pacer = AdaptivePacer()
    queue = deque(ids)
    attempts: Counter = Counter()
    progress = Progress(total=len(ids))

    while queue:
        chunk = [queue.popleft() for _ in range(min(config.BATCH_SIZE, len(queue)))]
        started = clock()
        result = client.get_metadata(chunk, headers=headers)

        save(result.messages)
        if result.fatal:
            raise result.fatal  # e.g. login revoked: stop instead of retrying for hours

        for mid in reversed(result.failed):
            attempts[mid] += 1
            if attempts[mid] >= config.MAX_ATTEMPTS:
                progress.gave_up += 1
            else:
                queue.appendleft(mid)

        # Deleted-since-listing messages count as done: there's nothing to fetch.
        progress.done += len(chunk) - len(result.failed)
        progress.pace = pacer.record(rate_limited=result.rate_limited)
        progress.rate_limited_batches += result.rate_limited
        if on_progress:
            on_progress(progress)

        # Gmail's Retry-After, when sent, is a minimum wait for the next batch.
        wait = max(progress.pace, result.retry_after) - (clock() - started)
        if queue and wait > 0:
            sleep(wait)

    return progress
