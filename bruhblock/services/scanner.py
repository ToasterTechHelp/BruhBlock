"""Catch-up scan: list recent mail, fetch headers for anything not cached yet."""

from __future__ import annotations

import sqlite3
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass

from bruhblock import config
from bruhblock.core.parsing import parse_message
from bruhblock.db import repo
from bruhblock.gmail.client import GmailClient
from bruhblock.gmail.pacing import AdaptivePacer


@dataclass
class Progress:
    total: int
    done: int = 0
    gave_up: int = 0
    pace: float = 0.0


@dataclass
class ScanResult:
    listed: int
    already_cached: int
    fetched: int
    gave_up: int


ProgressCallback = Callable[[Progress], None]


def catch_up(
    client: GmailClient,
    conn: sqlite3.Connection,
    days: int | None = None,
    *,
    on_progress: ProgressCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> ScanResult:
    days = days or config.DEFAULT_SCAN_DAYS
    ids = client.list_message_ids(config.SCAN_QUERY.format(days=days))
    known = repo.current_message_ids(conn)
    new_ids = [i for i in ids if i not in known]
    progress = fetch_metadata(client, conn, new_ids, on_progress=on_progress, sleep=sleep)
    return ScanResult(
        listed=len(ids),
        already_cached=len(ids) - len(new_ids),
        fetched=progress.done,
        gave_up=progress.gave_up,
    )


def fetch_metadata(
    client: GmailClient,
    conn: sqlite3.Connection,
    ids: list[str],
    *,
    pacer: AdaptivePacer | None = None,
    on_progress: ProgressCallback | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Progress:
    """Fetch and save headers in paced batches. Failed IDs are retried in the next batch."""
    pacer = pacer or AdaptivePacer()
    queue = deque(ids)
    attempts: Counter = Counter()
    progress = Progress(total=len(ids))

    while queue:
        chunk = [queue.popleft() for _ in range(min(config.BATCH_SIZE, len(queue)))]
        started = clock()
        result = client.get_metadata(chunk)

        repo.save_messages(conn, (parse_message(m) for m in result.messages))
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
        if on_progress:
            on_progress(progress)

        wait = progress.pace - (clock() - started)
        if queue and wait > 0:
            sleep(wait)

    return progress
