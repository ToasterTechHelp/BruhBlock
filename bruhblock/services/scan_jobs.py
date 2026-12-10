"""The scan jobs the web app runs in the background (see jobs/runner.py)."""

from __future__ import annotations

import sqlite3

from bruhblock.db import repo
from bruhblock.gmail import auth
from bruhblock.gmail.client import GmailAccessError, GmailClient
from bruhblock.services import scanner
from bruhblock.services.account import adopt_account

INBOX = "inbox_scan"
SENT = "sent_scan"
LABELS = {INBOX: "Mail scan", SENT: "Sent-folder scan"}


class WrongAccount(Exception):
    """The saved login is for a different Gmail account than the cached data."""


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


def _client(conn: sqlite3.Connection) -> GmailClient:
    client = GmailClient(auth.build_service())  # never opens a browser; raises SignInNeeded
    problem = adopt_account(conn, client.account_email().lower())
    if problem:
        raise WrongAccount(problem)
    return client


def _summary(result: scanner.ScanResult, noun: str) -> str:
    text = f"Listed {result.listed:,} {noun}, fetched {result.fetched:,} new."
    if result.pruned:
        text += f" Dropped {result.pruned:,} no longer in Gmail."
    if result.gave_up:
        text += f" Gave up on {result.gave_up:,} for now (retried next scan)."
    return text


def inbox_scan(conn: sqlite3.Connection, job_id: int) -> str:
    on_stage, on_progress = _callbacks(conn, job_id)
    result = scanner.catch_up(_client(conn), conn, on_stage=on_stage, on_progress=on_progress)
    return _summary(result, "messages")


def sent_scan(conn: sqlite3.Connection, job_id: int) -> str:
    on_stage, on_progress = _callbacks(conn, job_id)
    result = scanner.scan_sent(_client(conn), conn, on_stage=on_stage, on_progress=on_progress)
    return _summary(result, "sent messages")


JOBS = {INBOX: inbox_scan, SENT: sent_scan}


def describe_error(exc: Exception) -> tuple[bool, str]:
    """(needs sign-in, message to show) for a failed scan job."""
    if isinstance(exc, WrongAccount):
        return True, str(exc)
    if isinstance(exc, (auth.SignInNeeded, GmailAccessError)):
        return True, "Gmail login expired or was revoked. Click Connect Gmail, then scan again."
    return False, f"{type(exc).__name__}: {exc}"
