"""Page and fragment views (GET only, read-only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from bruhblock.core.decisions import LATER_PRESETS
from bruhblock.core.review import VIEWS
from bruhblock.db import repo
from bruhblock.services import review
from bruhblock.web.routes.deps import db
from bruhblock.web.routes.status import status_context

router = APIRouter()


def _render(request: Request, name: str, **context) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request, name, context)


def table_context(conn, view: str, q: str, sort: str, dir: str) -> dict:
    data = review.load(conn)
    rows = review.table(data, view if view in VIEWS else "review", q, sort, dir != "asc")
    counts = {v: len(review.table(data, v, "", "count", True)) for v in VIEWS}
    return dict(
        data=data, rows=rows, view=view, q=q, sort=sort, dir=dir, counts=counts, views=VIEWS
    )


@router.get("/", response_class=HTMLResponse)
def index(request: Request, view: str = "review", q: str = "", sort: str = "count",
          dir: str = "desc", conn=Depends(db)):
    domains = review.own_domains(conn)
    return _render(
        request,
        "index.html",
        own_domains=domains,
        suggested=review.suggested_domains(conn) if domains is None else [],
        **table_context(conn, view, q, sort, dir),
        **status_context(request, conn),
    )


@router.get("/table", response_class=HTMLResponse)
def table(request: Request, view: str = "review", q: str = "", sort: str = "count",
          dir: str = "desc", conn=Depends(db)):
    return _render(request, "_table.html", **table_context(conn, view, q, sort, dir))


@router.get("/company/{domain}", response_class=HTMLResponse)
def company(request: Request, domain: str, conn=Depends(db)):
    data = review.load(conn)
    found = review.company(data, domain)
    return _render(
        request,
        "_detail.html",
        c=found,
        domain=domain,
        hidden_until=data.hidden.get(domain),
        marked=data.marked,
        presets=LATER_PRESETS,
        account=repo.get_meta(conn, review.ACCOUNT_KEY, ""),
    )


@router.get("/keep", response_class=HTMLResponse)
def keep_page(request: Request, conn=Depends(db)):
    domains = review.own_domains(conn)
    return _render(
        request,
        "keep.html",
        rules=repo.keep_rules(conn),
        own_domains=domains,
        suggested=review.suggested_domains(conn),
        account=repo.get_meta(conn, review.ACCOUNT_KEY, ""),
    )
