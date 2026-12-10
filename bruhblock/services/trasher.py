"""Trash the chosen senders' mail, and undo it. Never deletes: Gmail empties its Trash
after 30 days, and until then Undo restores the exact messages logged here.

Three steps, each checked against the Keep list at that moment:
1. find_mail (preview): search Gmail (all time) per sender, check every result in
   code (exact sender, chosen alias, not kept, not starred/Important).
2. trash (after the user confirms the preview): search again, and trash only
   messages that are in both the preview and the fresh search, after a fresh
   keep check, so mail starred or kept since the preview is left alone.
3. restore (Undo): take exactly the logged message IDs back out of Trash.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from bruhblock import config
from bruhblock.core.queries import Found, exclusion_reason, sender_query
from bruhblock.core.parsing import MessageRecord
from bruhblock.db import repo
from bruhblock.gmail.client import GmailClient
from bruhblock.services import review, scanner

Pairs = frozenset[tuple[str, str]]  # chosen (sender, alias)


@dataclass
class FindResult:
    candidates: list[Found] = field(default_factory=list)
    excluded: Counter = field(default_factory=Counter)  # reason -> count
    unsearchable: list[str] = field(default_factory=list)  # senders that couldn't be searched


def _found(r: MessageRecord) -> Found:
    return Found(r.id, r.from_addr, r.from_domain, r.recipients, r.labels, r.subject, r.internal_date)


def to_detail(f: Found) -> str:
    return json.dumps(asdict(f))


def from_detail(text: str) -> Found:
    d = json.loads(text)
    return Found(**{**d, "recipients": tuple(d["recipients"]), "labels": tuple(d["labels"])})


def _list(client: GmailClient, pairs: Pairs, extra: str = "") -> tuple[set[str], list[str]]:
    """IDs the senders' searches (plus `extra` terms) return now, and senders that
    can't be searched."""
    ids: set[str] = set()
    unsearchable = []
    for sender in sorted({s for s, _ in pairs}):
        try:
            query = sender_query(sender)
        except ValueError:
            unsearchable.append(sender)
            continue
        ids.update(client.list_message_ids(f"{query} {extra}".strip()))
    return ids, unsearchable


def find_mail(
    client: GmailClient,
    conn: sqlite3.Connection,
    pairs: Pairs,
    *,
    on_progress: Callable[[scanner.Progress], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> FindResult:
    """Messages that would be trashed. Cached headers are used where available; older
    mail (outside the scanned period) is fetched but not added to the cache."""
    result = FindResult()
    ids, result.unsearchable = _list(client, pairs)
    cached = repo.cached_records(conn, ids)
    # Gmail's search leaves out Trash, so a cached TRASH label here is stale (the mail
    # was taken back out of Trash in Gmail itself).
    stale = [i for i, r in cached.items() if "TRASH" in r.labels]
    if stale:
        repo.set_trashed(conn, stale, False)
        for i in stale:
            cached[i] = dataclasses.replace(cached[i], labels=tuple(l for l in cached[i].labels if l != "TRASH"))
    fetched = scanner.fetch_records(client, sorted(ids - cached.keys()), on_progress=on_progress, sleep=sleep)
    keep, account, own_domains = review.identity(conn)
    for record in [*cached.values(), *fetched]:
        found = _found(record)
        reason = exclusion_reason(found, pairs, keep, account, own_domains)
        if reason:
            result.excluded[reason] += 1
        else:
            result.candidates.append(found)
    result.candidates.sort(key=lambda f: f.internal_date, reverse=True)
    return result


@dataclass
class TrashResult:
    trashed: int = 0
    skipped: int = 0
    missing: int = 0


def _relabel(
    client: GmailClient,
    conn: sqlite3.Connection,
    items: list[repo.JobItem],
    *,
    add: tuple[str, ...] = (),
    remove: tuple[str, ...] = (),
    on_progress: Callable[[int], None] | None = None,
) -> tuple[list[repo.JobItem], list[repo.JobItem]]:
    """Move job items' messages into or out of Trash in chunks, logging each item as
    'done' or 'failed' (no longer in Gmail). Returns (done, missing)."""
    all_done, all_missing = [], []
    for chunk in repo.chunks(items, config.TRASH_CHUNK):
        missing = set(client.modify_labels([i.ref for i in chunk], add=add, remove=remove))
        done = [i for i in chunk if i.ref not in missing]
        gone = [i for i in chunk if i.ref in missing]
        repo.set_items(conn, [i.id for i in done], "done")
        repo.set_items(conn, [i.id for i in gone], "failed")
        repo.set_trashed(conn, [i.ref for i in done], "TRASH" in add)
        all_done += done
        all_missing += gone
        if on_progress:
            on_progress(len(chunk))
    return all_done, all_missing


def trash(
    client: GmailClient,
    conn: sqlite3.Connection,
    pairs: Pairs,
    items: list[repo.JobItem],
    *,
    on_progress: Callable[[int], None] | None = None,
) -> TrashResult:
    """Trash pending 'trash' job items (from a confirmed preview), re-checking each."""
    result = TrashResult()
    if not items:
        return result
    fresh, _ = _list(client, pairs)
    in_inbox, _ = _list(client, pairs, "in:inbox")
    keep, account, own_domains = review.identity(conn)

    # Not found by the fresh search: starred, Important or deleted since the preview,
    # or already in Trash because an earlier, interrupted try of this run trashed it
    # just before stopping. Those still belong to this run (so Undo restores them).
    absent = [i for i in items if i.ref not in fresh]
    now_in_trash = {r.id for r in scanner.fetch_records(client, [i.ref for i in absent]) if "TRASH" in r.labels}
    already = [i for i in absent if i.ref in now_in_trash]
    repo.set_items(conn, [i.id for i in already], "done")
    repo.set_trashed(conn, [i.ref for i in already], True)
    skipped = [i for i in absent if i.ref not in now_in_trash]

    ok: list[repo.JobItem] = []
    for item in (i for i in items if i.ref in fresh):
        found = from_detail(item.detail)
        if exclusion_reason(found, pairs, keep, account, own_domains):
            skipped.append(item)  # e.g. kept since the preview
        else:
            # Undo puts mail back in the inbox only if it's there now (it may have been
            # archived since the scan the preview's labels came from).
            labels = tuple(l for l in found.labels if l != "INBOX") + (("INBOX",) if item.ref in in_inbox else ())
            ok.append(dataclasses.replace(item, detail=to_detail(dataclasses.replace(found, labels=labels))))
    repo.set_items(conn, [i.id for i in skipped], "skipped")
    repo.set_details(conn, [(i.id, i.detail) for i in ok])

    done, missing = _relabel(client, conn, ok, add=("TRASH",), on_progress=on_progress)
    return TrashResult(trashed=len(already) + len(done), skipped=len(skipped), missing=len(missing))


def restore(
    client: GmailClient,
    conn: sqlite3.Connection,
    trash_job_id: int,
    items: list[repo.JobItem],
    *,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[int, int]:
    """Take pending 'restore' items out of Trash. Messages that were in the inbox get
    the INBOX label back too. Returns (restored, no longer in Gmail)."""
    by_inbox: dict[bool, list[repo.JobItem]] = {True: [], False: []}
    for i in items:
        by_inbox["INBOX" in from_detail(i.detail).labels].append(i)
    restored = gone = 0
    for had_inbox, group in by_inbox.items():
        done, missing = _relabel(client, conn, group, add=("INBOX",) if had_inbox else (),
                                 remove=("TRASH",), on_progress=on_progress)
        repo.set_trash_items(conn, trash_job_id, [i.ref for i in done], "restored")
        # Gone from Gmail (Trash emptied): nothing left to undo for those.
        repo.set_trash_items(conn, trash_job_id, [i.ref for i in missing], "failed")
        restored += len(done)
        gone += len(missing)
    if restored:
        # A scan may have dropped trashed mail from the cache; a full listing finds it again.
        scanner.require_full_listing(conn)
    return restored, gone
