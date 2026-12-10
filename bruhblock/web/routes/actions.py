"""Review choices: keep, decide later, mark for unsubscribe, your domains.

Nothing here contacts Gmail or any company: these only record choices.
Unsubscribing and trashing start from routes/unsubscribe.py.
"""

from __future__ import annotations

from html import escape

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from bruhblock.core.grouping import SubscriptionKey
from bruhblock.db import repo
from bruhblock.services import keep, review
from bruhblock.web.routes.deps import db, render

router = APIRouter()

CHANGED = {"HX-Trigger": "review-changed"}  # the page reloads the company table
REFRESH = {"HX-Refresh": "true"}  # the page reloads entirely


def _note(text: str, status: int = 200, headers: dict | None = None) -> HTMLResponse:
    return HTMLResponse(f"<small>{escape(text)}</small>", status_code=status, headers=headers)


@router.post("/keep")
def add_keep(level: str = Form(...), value: str = Form(...), note: str = Form(""),
             refresh: int = Form(0), conn=Depends(db)):
    try:
        keep.add_rule(conn, level, value, note)
    except ValueError as exc:
        return _note(str(exc), 422)
    return _note("Kept.", headers=REFRESH if refresh else CHANGED)


@router.post("/keep/{rule_id}/delete")
def delete_keep(rule_id: int, conn=Depends(db)):
    keep.remove_rule(conn, rule_id)
    return _note("Removed.", headers=REFRESH)


@router.post("/later")
def decide_later(company: str = Form(...), preset: str = Form(...), conn=Depends(db)):
    try:
        until = review.decide_later(conn, company, preset)
    except ValueError as exc:
        return _note(str(exc), 422)
    return _note(f"Hidden until {until}.", headers=CHANGED)


@router.post("/later/clear")
def clear_later(company: str = Form(...), conn=Depends(db)):
    repo.clear_decision(conn, company)
    return _note("Shown again.", headers=CHANGED)


@router.post("/mark", response_class=HTMLResponse)
def mark(request: Request, company: str = Form(...), sender: str = Form(...),
         alias: str = Form(""), list_id: str = Form(""), marked: int = Form(0), conn=Depends(db)):
    key = SubscriptionKey(sender, alias, list_id)
    ok = review.mark(conn, company, key, bool(marked))
    response = render(
        request, "_mark.html", company=company, key=key, checked=bool(marked) and ok, refused=not ok
    )
    response.headers["HX-Trigger"] = "marks-changed"
    return response


@router.post("/mark-all")
def mark_all(company: str = Form(...), marked: int = Form(0), conn=Depends(db)):
    count = review.mark_all(conn, company, bool(marked))
    verb = "Ticked" if marked else "Cleared"
    return _note(f"{verb} {count}.", headers={"HX-Trigger": "detail-changed, marks-changed"})


@router.post("/settings/domains")
def set_domains(domains: str = Form(""), conn=Depends(db)):
    review.set_own_domains(conn, domains)
    return _note("Saved.", headers=REFRESH)
