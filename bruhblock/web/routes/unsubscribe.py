"""Unsubscribe confirm page, trash preview, Done page, retry, undo and resume.

Routes only validate and start jobs; the work happens in services/action_jobs.py.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from html import escape

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from bruhblock.core import unsubscribe as unsub_core
from bruhblock.db import repo
from bruhblock.services import action_jobs
from bruhblock.web.routes.deps import db, render
from bruhblock.web.routes.status import status_context

router = APIRouter()

TO_DONE = {"HX-Redirect": "/done"}


def _refused(exc: action_jobs.Refused) -> HTMLResponse:
    return HTMLResponse(f'<small class="warn">{escape(str(exc))}</small>', status_code=422)


@router.get("/unsubscribe/bar", response_class=HTMLResponse)
def bar(request: Request, conn=Depends(db)):
    return render(request, "_unsub_bar.html", ticked=len(repo.marked_subscriptions(conn)))


@router.get("/unsubscribe", response_class=HTMLResponse)
def confirm_page(request: Request, conn=Depends(db)):
    subs = repo.subscription_rows(conn, marked=True)
    planned = action_jobs.plan(conn, subs)
    return render(
        request,
        "unsubscribe.html",
        subs=subs,
        companies=action_jobs.group_by_company(planned, subs),
        counts=Counter(p.state for p in planned),
        SEND=unsub_core.SEND,
        COVERED=unsub_core.COVERED,
        **status_context(request, conn),
    )


@router.post("/unsubscribe/trash-preview", response_class=HTMLResponse)
def trash_preview_start(request: Request, subs: list[int] = Form(...), trash: int = Form(0),
                        fresh: int = Form(0), conn=Depends(db)):
    """The 'also trash their mail' checkbox: start (or drop) the trash preview."""
    sending = sum(p.state == unsub_core.SEND for p in action_jobs.plan(conn, repo.subscription_rows(conn, ids=subs)))
    if not trash:
        return render(request, "_trash_preview.html", job=None, sending=sending)
    try:
        job_id = action_jobs.start_find_mail(request.app.state.actions, conn, subs, fresh=bool(fresh))
    except action_jobs.Refused as exc:
        return _refused(exc)
    return _preview(request, conn, job_id, sending)


@router.get("/unsubscribe/trash-preview/{job_id}", response_class=HTMLResponse)
def trash_preview(request: Request, job_id: int, sending: int = 0, conn=Depends(db)):
    return _preview(request, conn, job_id, sending)


def _preview(request: Request, conn, job_id: int, sending: int) -> HTMLResponse:
    job = repo.get_job(conn, job_id)
    groups = action_jobs.preview(conn, job_id) if job and job.state == "done" else []
    return render(request, "_trash_preview.html", job=job, groups=groups,
                  total=sum(g.count for g in groups), sending=sending)


@router.post("/unsubscribe/run")
def run(request: Request, subs: list[int] = Form(...), trash: int = Form(0),
        find_job: int | None = Form(None), conn=Depends(db)):
    try:
        if trash and find_job is None:
            raise action_jobs.Refused("The trash preview isn't finished yet.")
        action_jobs.start_unsubscribe(request.app.state.actions, conn, subs, find_job if trash else None)
    except action_jobs.Refused as exc:
        return _refused(exc)
    return HTMLResponse("", headers=TO_DONE)


def done_context(conn) -> dict:
    runs = repo.jobs_of_kind(conn, [action_jobs.UNSUBSCRIBE, action_jobs.RESTORE])
    undoable = {j.id for j in runs if action_jobs.undoable(conn, j)}
    resumable = {j.id for j in runs if action_jobs.resumable(conn, j)}
    by_company = defaultdict(list)
    for s in repo.subscription_rows(conn, acted_on=True):
        by_company[s.company].append(s)
    retryable = [s.id for subs in by_company.values() for s in subs if s.unsub_state in action_jobs.RETRYABLE]
    return dict(runs=runs, undoable=undoable, resumable=resumable, by_company=dict(sorted(by_company.items())),
                retryable=retryable, labels=action_jobs.LABELS)


@router.get("/done", response_class=HTMLResponse)
def done_page(request: Request, conn=Depends(db)):
    return render(request, "done.html", **done_context(conn), **status_context(request, conn))


@router.get("/done/body", response_class=HTMLResponse)
def done_body(request: Request, conn=Depends(db)):
    return render(request, "_done_body.html", **done_context(conn))


@router.post("/retry")
def retry(request: Request, subs: list[int] = Form(...), conn=Depends(db)):
    try:
        action_jobs.start_retry(request.app.state.actions, conn, subs)
    except action_jobs.Refused as exc:
        return _refused(exc)
    return HTMLResponse("", headers=TO_DONE)


@router.post("/undo/{job_id}")
def undo(request: Request, job_id: int, conn=Depends(db)):
    try:
        action_jobs.start_undo(request.app.state.actions, conn, job_id)
    except action_jobs.Refused as exc:
        return _refused(exc)
    return HTMLResponse("", headers=TO_DONE)


@router.post("/resume/{job_id}")
def resume(request: Request, job_id: int, conn=Depends(db)):
    try:
        action_jobs.resume(request.app.state.actions, conn, job_id)
    except action_jobs.Refused as exc:
        return _refused(exc)
    return HTMLResponse("", headers=TO_DONE)
