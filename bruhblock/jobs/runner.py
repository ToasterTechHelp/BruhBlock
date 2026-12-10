"""Background jobs, run one at a time in a worker thread inside the server.

Each runner is one queue. The app has two: scans (they share one Gmail quota, so
they run in order rather than together) and actions (unsubscribe, trash, undo),
so an action never waits behind a long scan.
Progress is saved to the jobs table, so the page shows it after a refresh. If
the server stops mid-job, the job is marked 'interrupted' at the next start and
the page offers to resume it. Resuming is safe: scans skip what's cached, and
action jobs record each item's result (job_items) and only redo unfinished ones.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import deque
from collections.abc import Callable

from bruhblock.db import connection, repo

# kind -> function(conn, job_id). Registered by the app (see web/app.py).
JobFunction = Callable[[sqlite3.Connection, int], str]


class JobRunner:
    def __init__(self, jobs: dict[str, JobFunction], on_error: Callable[[str, Exception], str] | None = None):
        """on_error(kind, exc) returns the message to save; it may also react (e.g. sign-in state)."""
        self._jobs = jobs
        self._on_error = on_error
        self._lock = threading.Lock()
        self._queue: deque[tuple[int, str]] = deque()
        self._pending: set[str] = set()  # kinds queued or running
        self._worker: threading.Thread | None = None

    def start(self, kind: str, params: dict | None = None, *, resume: int | None = None) -> int | None:
        """Queue a job (or, with `resume`, queue that interrupted or failed job again:
        action jobs then carry on with their unfinished items). Returns the job id, or None if one of
        that kind is already queued or running."""
        if kind not in self._jobs:
            raise ValueError(f"Unknown job: {kind}")
        with self._lock:
            if kind in self._pending:
                return None
            conn = connection.connect(run_migrations=False)
            try:
                if resume is None:
                    job_id = repo.create_job(conn, kind, params)
                else:
                    job = repo.get_job(conn, resume)
                    if job is None or job.kind != kind or job.state not in ("interrupted", "failed"):
                        return None
                    job_id = resume
                    repo.update_job(conn, job_id, state="queued", error="", finished_at=None)
            finally:
                conn.close()
            self._pending.add(kind)
            self._queue.append((job_id, kind))
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, daemon=True, name="jobs")
                self._worker.start()
        return job_id

    def active(self) -> bool:
        with self._lock:
            return bool(self._pending)

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._worker = None
                    return
                job_id, kind = self._queue.popleft()
            try:
                self.run_now(job_id, kind)
            finally:
                with self._lock:
                    self._pending.discard(kind)

    def run_now(self, job_id: int, kind: str) -> None:
        """Run one job in this thread, recording its outcome."""
        conn = connection.connect(run_migrations=False)
        try:
            repo.update_job(conn, job_id, state="running")
            try:
                detail = self._jobs[kind](conn, job_id)
            except Exception as exc:
                message = self._on_error(kind, exc) if self._on_error else str(exc)
                repo.update_job(conn, job_id, state="failed", error=message)
            else:
                repo.update_job(conn, job_id, state="done", detail=detail)
        finally:
            conn.close()
