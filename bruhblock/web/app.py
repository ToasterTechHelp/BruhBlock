"""FastAPI app: the review page. Routes are thin; logic lives in services and core."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from bruhblock.db import connection, repo
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import action_jobs, review, scan_jobs
from bruhblock.services.account import Account, describe_job_error
from bruhblock.web import security

HERE = Path(__file__).parent


def _when(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d") if ms else ""


def _ago(seconds: int | None) -> str:
    """'5 minutes ago', '3 hours ago', '2 days ago' for a unix time in seconds."""
    if not seconds:
        return ""
    mins = max(0, int(time.time() - seconds)) // 60
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if mins >= size or size == 1:
            n = mins // size
            return f"{n} {unit}{'s' if n != 1 else ''} ago"


def make_templates(csrf_token: str) -> Jinja2Templates:
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["day"] = _when
    templates.env.filters["ago"] = _ago
    templates.env.filters["num"] = "{:,}".format
    templates.env.filters["sday"] = lambda s: _when(s * 1000 if s else None)  # seconds -> date
    templates.env.globals["csrf_token"] = csrf_token
    return templates


def create_app(*, check_account: bool = True) -> FastAPI:
    account = Account()

    def on_job_error(kind: str, exc: Exception) -> str:
        sign_in, message = describe_job_error(exc)
        if sign_in:
            account.needs_sign_in(message)
        return message

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = connection.connect()  # applies migrations (backing up first)
        try:
            repo.mark_unfinished_jobs_interrupted(conn)
            review.record_visit(conn)
        finally:
            conn.close()
        if check_account:
            account.check_in_background()
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    token = security.new_token()
    app.add_middleware(security.LocalOnlyMiddleware, token=token)
    app.state.account = account
    # Two queues: scans run one at a time (they'd compete for Gmail's quota), and
    # unsubscribe / trash / undo jobs run in their own queue so they never wait
    # behind a long scan. They're small; if both together hit Gmail's rate limit,
    # Gmail calls retry and the scan's pacing slows down.
    app.state.scans = JobRunner(scan_jobs.JOBS, on_error=on_job_error)
    app.state.actions = JobRunner(action_jobs.JOBS, on_error=on_job_error)
    app.state.templates = make_templates(token)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    from bruhblock.web.routes import actions, pages, status, unsubscribe

    app.include_router(pages.router)
    app.include_router(actions.router)
    app.include_router(status.router)
    app.include_router(unsubscribe.router)
    return app
