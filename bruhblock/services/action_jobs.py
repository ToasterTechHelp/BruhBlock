"""Unsubscribe, trash and undo, run as background jobs (see jobs/runner.py).

- find_mail: the trash preview. Searches Gmail for the ticked senders' mail and
  stores what would be trashed as 'candidate' items.
- unsubscribe: sends the one-click requests for the ticked subscriptions, then,
  if the user confirmed a preview, trashes its candidates (checked again).
- restore: Undo for a trash: takes exactly the logged messages out of Trash.

Each item's result is saved as it happens (job_items), so a job interrupted by a
restart resumes with only its unfinished items. Every run re-checks the plan
(keep rules, newest email, DMARC) before sending, including on resume.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from bruhblock import config
from bruhblock.core import unsubscribe as unsub_core
from bruhblock.core.addresses import alias_for
from bruhblock.core.queries import Found
from bruhblock.db import repo
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import review, trasher, unsubscriber
from bruhblock.services.account import connected_client

FIND = "find_mail"
UNSUBSCRIBE = "unsubscribe"
RESTORE = "restore"
LABELS = {UNSUBSCRIBE: "Unsubscribe", RESTORE: "Undo trash", FIND: "Find mail to trash"}
RETRYABLE = ("failed", "skipped")


class Refused(Exception):
    """An action that can't start; the message is shown to the user."""


# ---------------------------------------------------------------- planning


def plan(conn: sqlite3.Connection, subs: list[repo.SubscriptionRow]) -> list[unsub_core.Planned]:
    """What happens to each subscription if unsubscribed now (checked against the cache)."""
    messages = repo.message_records(conn, {s.key.sender for s in subs})
    return unsub_core.plan(
        [unsub_core.Ticked(s.id, s.key) for s in subs],
        messages,
        *review.identity(conn),
        config.UNSUB_CAP_PER_SENDER,
    )


def pairs_of(subs: list[repo.SubscriptionRow]) -> trasher.Pairs:
    return frozenset((s.key.sender, s.key.alias) for s in subs)


@dataclass
class PreviewGroup:
    sender: str
    alias: str
    count: int = 0
    samples: list[Found] = field(default_factory=list)


def preview(conn: sqlite3.Connection, find_job_id: int, samples: int = 5) -> list[PreviewGroup]:
    """The trash preview: candidates grouped by sender + alias, busiest first."""
    groups: dict[tuple[str, str], PreviewGroup] = {}
    pairs = {tuple(p) for p in (repo.get_job(conn, find_job_id).params.get("pairs") or [])}
    candidates = [trasher.from_detail(i.detail) for i in repo.job_items(conn, find_job_id, "candidate")]
    candidates.sort(key=lambda f: f.internal_date, reverse=True)
    _, account, own = review.identity(conn)
    for f in candidates:
        alias = alias_for(f.recipients, account, own)
        if (f.from_addr, alias) not in pairs:
            continue
        group = groups.setdefault((f.from_addr, alias), PreviewGroup(f.from_addr, alias))
        group.count += 1
        if len(group.samples) < samples:
            group.samples.append(f)
    return sorted(groups.values(), key=lambda g: (-g.count, g.sender, g.alias))


# ---------------------------------------------------------------- starting


def _rows(conn: sqlite3.Connection, sub_ids: list[int]) -> list[repo.SubscriptionRow]:
    ids = sorted(set(sub_ids))
    rows = repo.subscription_rows(conn, ids=ids)
    if not ids or len(rows) != len(ids):
        raise Refused("Nothing to unsubscribe from (reload the page).")
    return rows


def _marked(conn: sqlite3.Connection, sub_ids: list[int]) -> list[repo.SubscriptionRow]:
    rows = _rows(conn, sub_ids)
    if not all(r.marked for r in rows):
        raise Refused("The ticked subscriptions changed. Reload the page and check again.")
    return rows


def _start(runner: JobRunner, kind: str, params: dict, busy: str) -> int:
    job_id = runner.start(kind, params)
    if job_id is None:
        raise Refused(busy)
    return job_id


def start_find_mail(runner: JobRunner, conn: sqlite3.Connection, sub_ids: list[int],
                    fresh: bool = False) -> int:
    """Start the trash preview, or reuse the newest one for exactly these subscriptions
    (finished or still going) unless `fresh` asks for a new search."""
    rows = _marked(conn, sub_ids)
    if not fresh:
        wanted = sorted(r.id for r in rows)
        for job in repo.jobs_of_kind(conn, [FIND]):
            if job.state in ("queued", "running", "done") and sorted(job.params.get("subs", [])) == wanted:
                return job.id
    params = {"subs": [r.id for r in rows], "pairs": sorted(map(list, pairs_of(rows)))}
    return _start(runner, FIND, params, "Already searching for mail; wait for it to finish.")


def check_preview(conn: sqlite3.Connection, find_job_id: int, sub_ids: list[int]) -> None:
    """The trash preview must be finished and for exactly these subscriptions. Its age
    doesn't matter: the run lists the mail again and trashes only what is in both."""
    job = repo.get_job(conn, find_job_id)
    if job is None or job.kind != FIND or job.state != "done":
        raise Refused("The trash preview isn't finished. Wait for it, or untick 'also trash'.")
    if sorted(job.params.get("subs", [])) != sorted(set(sub_ids)):
        raise Refused("The ticked subscriptions changed since the preview. Reload and preview again.")


def start_unsubscribe(runner: JobRunner, conn: sqlite3.Connection, sub_ids: list[int],
                      find_job_id: int | None = None) -> int:
    rows = _marked(conn, sub_ids)
    if find_job_id is not None:
        check_preview(conn, find_job_id, sub_ids)
    params = {"subs": [r.id for r in rows], "trash_from": find_job_id}
    return _start(runner, UNSUBSCRIBE, params, "An unsubscribe run is already going.")


def start_retry(runner: JobRunner, conn: sqlite3.Connection, sub_ids: list[int]) -> int:
    rows = _rows(conn, sub_ids)
    if not all(r.unsub_state in RETRYABLE for r in rows):
        raise Refused("Only failed or skipped unsubscribes can be retried.")
    params = {"subs": [r.id for r in rows], "trash_from": None, "retry": True}
    return _start(runner, UNSUBSCRIBE, params, "An unsubscribe run is already going.")


def undoable(conn: sqlite3.Connection, job: repo.JobRow) -> bool:
    """An unsubscribe run with trashed mail that hasn't been restored yet."""
    return job.kind == UNSUBSCRIBE and repo.has_items(conn, job.id, ["done"], kind="trash")


def start_undo(runner: JobRunner, conn: sqlite3.Connection, job_id: int) -> int:
    job = repo.get_job(conn, job_id)
    if job is None or not undoable(conn, job):
        raise Refused("Nothing from that run is left in Trash to restore.")
    return _start(runner, RESTORE, {"undo": job_id}, "An undo is already going.")


def resumable(conn: sqlite3.Connection, job: repo.JobRow) -> bool:
    """An unsubscribe or undo run that stopped (server restart, or an error such as an
    expired Gmail login) with items left. Resuming re-checks everything left."""
    return (job.kind in (UNSUBSCRIBE, RESTORE) and job.state in ("interrupted", "failed")
            and repo.has_items(conn, job.id, ["pending"]))


def resume(runner: JobRunner, conn: sqlite3.Connection, job_id: int) -> int:
    job = repo.get_job(conn, job_id)
    if job is None or not resumable(conn, job):
        raise Refused("Only an unsubscribe or undo run that stopped with work left can be resumed.")
    if runner.start(job.kind, resume=job_id) is None:
        raise Refused("That run can't be resumed now (one like it is already going).")
    return job_id


# ---------------------------------------------------------------- jobs


def find_mail_job(conn: sqlite3.Connection, job_id: int) -> str:
    job = repo.get_job(conn, job_id)
    pairs = frozenset(tuple(p) for p in job.params["pairs"])
    client = connected_client(conn)
    repo.update_job(conn, job_id, detail="Searching Gmail (all time)")

    def on_progress(p) -> None:
        repo.update_job(conn, job_id, done=p.done, total=p.total, detail="Reading older emails' headers")

    result = trasher.find_mail(client, conn, pairs, on_progress=on_progress)
    repo.add_items(conn, job_id, "candidate", [(f.id, "pending", trasher.to_detail(f)) for f in result.candidates])
    text = f"Found {len(result.candidates):,} emails to trash."
    if result.excluded:
        text += " Left alone: " + ", ".join(f"{n:,} {reason}" for reason, n in result.excluded.most_common()) + "."
    if result.unsearchable:
        text += f" Couldn't search for {', '.join(result.unsearchable)}."
    return text


def unsubscribe_job(conn: sqlite3.Connection, job_id: int) -> str:
    job = repo.get_job(conn, job_id)
    subs = repo.subscription_rows(conn, ids=job.params["subs"])
    by_id = {s.id: s for s in subs}
    repo.add_items(conn, job_id, "unsubscribe", [(str(s.id), "pending", "") for s in subs])
    if job.params.get("trash_from"):
        candidates = repo.job_items(conn, job.params["trash_from"], "candidate")
        repo.add_items(conn, job_id, "trash", [(c.ref, "pending", c.detail) for c in candidates])

    # Checked now, not when ticked: keep rules, newest email, one-click, DMARC, cap.
    pending = repo.job_items(conn, job_id, "unsubscribe", ["pending"])
    planned = {p.sub_id: p for p in plan(conn, [by_id[int(i.ref)] for i in pending])}
    requests, sending = [], {}
    for item in pending:
        p = planned[int(item.ref)]
        if p.state == unsub_core.SEND:
            requests.append(unsubscriber.Request(item.id, p.url))
            sending[item.id] = p
        else:
            repo.set_items(conn, [item.id], "done" if p.state == unsub_core.COVERED else "skipped", p.reason)
            repo.set_unsubscribe_result(conn, p.sub_id, p.state, p.reason, message_id=p.message_id, job_id=job_id)

    total = sum(repo.item_counts(conn, job_id).values())
    counts = Counter()

    def progress(detail: str) -> None:
        done = sum(n for (_, state), n in repo.item_counts(conn, job_id).items() if state != "pending")
        repo.update_job(conn, job_id, done=done, total=total, detail=detail)

    def on_result(outcome: unsubscriber.Outcome) -> None:
        p = sending[outcome.item_id]
        repo.set_items(conn, [outcome.item_id], "done" if outcome.sent else "failed", outcome.detail)
        repo.set_unsubscribe_result(conn, p.sub_id, "sent" if outcome.sent else "failed", outcome.detail,
                                    url=p.url, message_id=p.message_id, job_id=job_id)
        counts["sent" if outcome.sent else "failed"] += 1
        progress(f"Sending unsubscribe requests ({counts['sent']} sent, {counts['failed']} failed)")

    progress("Sending unsubscribe requests")
    unsubscriber.send_all(requests, on_result)

    trash_items = repo.job_items(conn, job_id, "trash", ["pending"])
    if trash_items:
        progress(f"Moving {len(trash_items):,} emails to Trash")
        trasher.trash(connected_client(conn), conn, pairs_of(subs), trash_items,
                      on_progress=lambda n: progress("Moving emails to Trash"))
    return summary(conn, job_id)


def summary(conn: sqlite3.Connection, job_id: int) -> str:
    subs = repo.subscription_rows(conn, ids=repo.get_job(conn, job_id).params.get("subs", []))
    states = Counter(s.unsub_state for s in subs)
    parts = [f"{states[s]:,} {label}" for s, label in
             (("sent", "unsubscribed"), ("failed", "failed"), ("skipped", "skipped"), ("covered", "covered"))
             if states[s]]
    counts = repo.item_counts(conn, job_id)
    trashed = counts.get(("trash", "done"), 0) + counts.get(("trash", "restored"), 0)
    if trashed or counts.get(("trash", "skipped")):
        parts.append(f"{trashed:,} emails trashed")
        if counts.get(("trash", "skipped")):
            parts.append(f"{counts[('trash', 'skipped')]:,} left alone (starred, Important or kept since the preview)")
    return ", ".join(parts).capitalize() + "." if parts else "Nothing to do."


def restore_job(conn: sqlite3.Connection, job_id: int) -> str:
    source = repo.get_job(conn, job_id).params["undo"]
    repo.add_items(conn, job_id, "restore",
                   [(i.ref, "pending", i.detail) for i in repo.job_items(conn, source, "trash", ["done"])])
    items = repo.job_items(conn, job_id, "restore", ["pending"])
    total = len(repo.job_items(conn, job_id, "restore"))
    done = total - len(items)
    repo.update_job(conn, job_id, done=done, total=total, detail="Taking emails out of Trash")

    def on_progress(n: int) -> None:
        nonlocal done
        done += n
        repo.update_job(conn, job_id, done=done, total=total)

    restored, gone = trasher.restore(connected_client(conn), conn, source, items, on_progress=on_progress)
    text = f"Restored {restored:,} emails."
    if gone:
        text += f" {gone:,} were no longer in Gmail (Trash is emptied after 30 days)."
    return text


JOBS = {FIND: find_mail_job, UNSUBSCRIBE: unsubscribe_job, RESTORE: restore_job}


def group_by_company(planned: list[unsub_core.Planned], subs: list[repo.SubscriptionRow]):
    """{company: [(subscription, planned)]} for the confirm page."""
    by_id = {s.id: s for s in subs}
    out: dict[str, list] = defaultdict(list)
    for p in planned:
        out[by_id[p.sub_id].company].append((by_id[p.sub_id], p))
    return dict(sorted(out.items()))
