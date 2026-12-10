"""Builds the review page's data from the database (read-only toward Gmail)."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import date

from bruhblock import config
from bruhblock.core import review as review_core
from bruhblock.core.addresses import parse_domains, suggest_own_domains
from bruhblock.core.decisions import LATER_PRESETS, later_active, later_until
from bruhblock.core.grouping import Company, GroupingContext, SubscriptionKey, group_messages
from bruhblock.core.keep import KeepList
from bruhblock.db import repo

OWN_DOMAINS_KEY = "own_domains"
ACCOUNT_KEY = "account_email"
LAST_VISIT_KEY = "last_visit"
PREVIOUS_VISIT_KEY = "previous_visit"


@dataclass
class ReviewData:
    companies: list[Company]  # every company with mail that isn't kept
    kept_messages: int
    hidden: dict[str, str]  # company -> until date, for active "decide later"s
    marked: set[SubscriptionKey]
    total_messages: int


def own_domains(conn: sqlite3.Connection) -> tuple[str, ...] | None:
    """Your custom domains, or None if they haven't been set yet."""
    value = repo.get_meta(conn, OWN_DOMAINS_KEY)
    return None if value is None else parse_domains(value)


def set_own_domains(conn: sqlite3.Connection, text: str) -> tuple[str, ...]:
    domains = parse_domains(text)
    repo.set_meta(conn, OWN_DOMAINS_KEY, " ".join(domains))
    return domains


def suggested_domains(conn: sqlite3.Connection) -> list[str]:
    return suggest_own_domains(repo.recipient_lists(conn), repo.get_meta(conn, ACCOUNT_KEY, ""))


def record_visit(conn: sqlite3.Connection, now: int | None = None) -> None:
    """Called at server start. Starts closer together than VISIT_GAP_HOURS are one visit,
    so restarting the server doesn't wipe the "new since last visit" flags."""
    now = now or int(time.time())
    last = repo.get_meta(conn, LAST_VISIT_KEY)
    if last is None or now - int(last) >= config.VISIT_GAP_HOURS * 3600:
        if last is not None:
            repo.set_meta(conn, PREVIOUS_VISIT_KEY, last)
        repo.set_meta(conn, LAST_VISIT_KEY, str(now))


def load(conn: sqlite3.Connection, today: date | None = None, now_ms: int | None = None) -> ReviewData:
    today = today or date.today()
    previous = repo.get_meta(conn, PREVIOUS_VISIT_KEY)
    messages = repo.review_messages(conn)
    ctx = GroupingContext(
        keep=KeepList(repo.keep_rules(conn)),
        account=repo.get_meta(conn, ACCOUNT_KEY, ""),
        own_domains=own_domains(conn) or (),
        written_to=repo.written_to_addresses(conn),
        now_ms=now_ms or int(time.time() * 1000),
        previous_visit_ms=int(previous) * 1000 if previous else None,
        window_days=config.RATE_WINDOW_DAYS,
        transactional_share=config.TRANSACTIONAL_SHARE,
    )
    companies, kept = group_messages(messages, ctx)
    hidden = {c: u for c, u in repo.later_decisions(conn).items() if later_active(u, today)}
    return ReviewData(
        companies=companies,
        kept_messages=kept,
        hidden=hidden,
        marked=repo.marked_subscriptions(conn),
        total_messages=len(messages),
    )


def table(data: ReviewData, view: str, query: str, sort: str, descending: bool) -> list[Company]:
    rows = review_core.select(
        data.companies, view=view, query=query, hidden=data.hidden, marked=data.marked
    )
    return review_core.sort(rows, sort, descending)


def company(data: ReviewData, domain: str) -> Company | None:
    return next((c for c in data.companies if c.domain == domain), None)


def mark(conn: sqlite3.Connection, domain: str, key: SubscriptionKey, marked: bool) -> bool:
    """Record an unsubscribe choice. Refused (False) unless the subscription is currently
    shown for review: not kept, and offering one-click unsubscribe."""
    if marked:
        found = company(load(conn), domain)
        sub = next((s for s in found.subscriptions if s.key == key), None) if found else None
        if sub is None or not sub.one_click:
            return False
    repo.set_marked(conn, domain, key, marked)
    return True


def mark_all(conn: sqlite3.Connection, domain: str, marked: bool) -> int:
    """Tick (or untick) every subscription of a company that can be marked. Returns how many."""
    found = company(load(conn), domain)
    if found is None:
        return 0
    subs = [s for s in found.subscriptions if s.one_click or not marked]
    for s in subs:
        repo.set_marked(conn, domain, s.key, marked)
    return len(subs)


def decide_later(conn: sqlite3.Connection, domain: str, preset: str, today: date | None = None) -> str:
    """Hide a company until a preset date. Returns the date; ValueError for an unknown preset."""
    if preset not in LATER_PRESETS:
        raise ValueError(f"Unknown choice: {preset!r}")
    until = later_until(LATER_PRESETS[preset], today or date.today())
    repo.set_later(conn, domain, until)
    return until
