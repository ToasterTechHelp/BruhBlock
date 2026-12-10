"""FastAPI app: the review page. Routes are thin; logic lives in services and core."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from bruhblock.db import connection, repo
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import review, scan_jobs
from bruhblock.services.account import Account
from bruhblock.web import security

HERE = Path(__file__).parent


def _when(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d") if ms else ""


def make_templates(csrf_token: str) -> Jinja2Templates:
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["day"] = _when
    templates.env.globals["csrf_token"] = csrf_token
    return templates


def create_app(*, check_account: bool = True) -> FastAPI:
    account = Account()

    def on_job_error(kind: str, exc: Exception) -> str:
        if isinstance(exc, scan_jobs.WrongAccount):
            account.needs_sign_in(str(exc))
            return f"{exc} Click Connect Gmail and sign in with the right account."
        if scan_jobs.needs_sign_in(exc):
            account.needs_sign_in("Your Gmail login expired or was revoked.")
            return "Gmail login expired or was revoked. Click Connect Gmail, then scan again."
        return f"{type(exc).__name__}: {exc}"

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
    app.state.runner = JobRunner(scan_jobs.JOBS, on_error=on_job_error)
    app.state.templates = make_templates(token)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    from bruhblock.web.routes import actions, pages, status

    app.include_router(pages.router)
    app.include_router(actions.router)
    app.include_router(status.router)
    return app
