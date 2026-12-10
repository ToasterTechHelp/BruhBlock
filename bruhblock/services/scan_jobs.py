"""The scan jobs the web app runs in the background (see jobs/runner.py)."""

from __future__ import annotations

import sqlite3

from bruhblock.db import repo
from bruhblock.services import scanner
from bruhblock.services.account import connected_client

INBOX = "inbox_scan"
SENT = "sent_scan"
LABELS = {INBOX: "Mail scan", SENT: "Sent-folder scan"}


def _callbacks(conn: sqlite3.Connection, job_id: int):
    stage = ""

    def on_stage(text: str) -> None:
        nonlocal stage
        stage = text
        repo.update_job(conn, job_id, detail=text, done=0, total=0)

    def on_progress(p: scanner.Progress) -> None:
        detail = stage
        if p.rate_limited_batches:
            detail += f" (Gmail asked to slow down {p.rate_limited_batches}x; now {p.pace:.1f}s between batches)"
        repo.update_job(conn, job_id, done=p.done, total=p.total, detail=detail)

    return on_stage, on_progress


def _summary(result: scanner.ScanResult, noun: str) -> str:
    text = f"Listed {result.listed:,} {noun}, fetched {result.fetched:,} new."
    if result.pruned:
        text += f" Dropped {result.pruned:,} no longer in Gmail."
    if result.gave_up:
        text += f" Gave up on {result.gave_up:,} for now (retried next scan)."
    return text


def inbox_scan(conn: sqlite3.Connection, job_id: int) -> str:
    on_stage, on_progress = _callbacks(conn, job_id)
    result = scanner.catch_up(connected_client(conn), conn, on_stage=on_stage, on_progress=on_progress)
    return _summary(result, "messages")


def sent_scan(conn: sqlite3.Connection, job_id: int) -> str:
    on_stage, on_progress = _callbacks(conn, job_id)
    result = scanner.scan_sent(connected_client(conn), conn, on_stage=on_stage, on_progress=on_progress)
    return _summary(result, "sent messages")


JOBS = {INBOX: inbox_scan, SENT: sent_scan}

