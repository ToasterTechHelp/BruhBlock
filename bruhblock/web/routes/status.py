"""Sign-in and scan status, polled by the page while something is running."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from bruhblock.db import repo
from bruhblock.services import action_jobs, review, scan_jobs
from bruhblock.web.routes.deps import db, render

router = APIRouter()


def status_context(request: Request, conn) -> dict:
    account = request.app.state.account.state
    active = request.app.state.scans.active() or request.app.state.actions.active() or account.busy
    jobs = repo.latest_jobs(conn)
    runs = [j for j in (jobs.get(action_jobs.UNSUBSCRIBE), jobs.get(action_jobs.RESTORE)) if j]
    return dict(
        account=account,
        account_email=review.account_email(conn),
        jobs=jobs,
        job_labels=scan_jobs.LABELS,
        action_run=max(runs, key=lambda j: j.id, default=None),
        action_labels=action_jobs.LABELS,
        active=active,
        cached=repo.count_messages(conn),
    )


def _status(request: Request, conn, was_active: bool = False) -> HTMLResponse:
    context = status_context(request, conn)
    response = render(request, "_status.html", **context)
    if was_active and not context["active"]:
        response.headers["HX-Trigger"] = "review-changed"  # a scan just finished: refresh table
    return response


@router.get("/status", response_class=HTMLResponse)
def status(request: Request, was_active: int = 0, conn=Depends(db)):
    return _status(request, conn, bool(was_active))


@router.post("/scan/{kind}", response_class=HTMLResponse)
def start_scan(request: Request, kind: str, conn=Depends(db)):
    if kind in scan_jobs.JOBS:
        request.app.state.scans.start(kind)
    return _status(request, conn)


@router.post("/connect", response_class=HTMLResponse)
def connect(request: Request, conn=Depends(db)):
    request.app.state.account.start_sign_in()
    return _status(request, conn)


@router.post("/check-login", response_class=HTMLResponse)
def check_login(request: Request, conn=Depends(db)):
    request.app.state.account.check_in_background()
    return _status(request, conn)
