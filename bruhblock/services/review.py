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
    unsub: dict[SubscriptionKey, repo.SubscriptionRow]  # latest unsubscribe result, if any
    handled: set[SubscriptionKey]  # unsubscribed or covered
    done: set[str]  # companies with nothing left to unsubscribe (shown on the Done page)


def identity(conn: sqlite3.Connection) -> tuple[KeepList, str, tuple[str, ...]]:
    """(keep list, your Gmail address, your custom domains): what every keep and
    alias check needs."""
    return keep_list(conn), account_email(conn), own_domains(conn) or ()


def account_email(conn: sqlite3.Connection) -> str:
    """Your Gmail address, or '' before you've connected."""
    return repo.get_meta(conn, ACCOUNT_KEY, "")


def own_domains(conn: sqlite3.Connection) -> tuple[str, ...] | None:
    """Your custom domains, or None if they haven't been set yet."""
    value = repo.get_meta(conn, OWN_DOMAINS_KEY)
    return None if value is None else parse_domains(value)


def set_own_domains(conn: sqlite3.Connection, text: str) -> tuple[str, ...]:
    domains = parse_domains(text)
    repo.set_meta(conn, OWN_DOMAINS_KEY, " ".join(domains))
    unmark_unreviewable(conn)  # aliases are part of subscription keys, so keys may change
    return domains


def suggested_domains(conn: sqlite3.Connection) -> list[str]:
    return suggest_own_domains(repo.recipient_lists(conn), account_email(conn))


def record_visit(conn: sqlite3.Connection, now: int | None = None) -> None:
    """Called at server start. Starts closer together than VISIT_GAP_HOURS are one visit,
    so restarting the server doesn't wipe the "new since last visit" flags."""
    now = now or int(time.time())
    last = repo.get_meta(conn, LAST_VISIT_KEY)
    if last is None or now - int(last) >= config.VISIT_GAP_HOURS * 3600:
        if last is not None:
            repo.set_meta(conn, PREVIOUS_VISIT_KEY, last)
        repo.set_meta(conn, LAST_VISIT_KEY, str(now))


def load(
    conn: sqlite3.Connection,
    today: date | None = None,
    now_ms: int | None = None,
    domain: str | None = None,
) -> ReviewData:
    """Group cached mail for review. With `domain`, only that company's mail is read
    (same result for that company: grouping and keep rules work per message)."""
    today = today or date.today()
    previous = repo.get_meta(conn, PREVIOUS_VISIT_KEY)
    messages = repo.review_messages(conn, domain)
    keep, account, own = identity(conn)
    ctx = GroupingContext(
        keep=keep,
        account=account,
        own_domains=own,
        written_to=repo.written_to_addresses(conn),
        now_ms=now_ms or int(time.time() * 1000),
        previous_visit_ms=int(previous) * 1000 if previous else None,
        window_days=config.RATE_WINDOW_DAYS,
        transactional_share=config.TRANSACTIONAL_SHARE,
    )
    companies, kept = group_messages(messages, ctx)
    hidden = {c: u for c, u in repo.later_decisions(conn).items() if later_active(u, today)}
    unsub = repo.unsubscribe_states(conn)
    handled = {k for k, s in unsub.items() if s.unsub_state in repo.HANDLED}
    return ReviewData(
        companies=companies,
        kept_messages=kept,
        hidden=hidden,
        marked=repo.marked_subscriptions(conn),
        total_messages=len(messages),
        unsub=unsub,
        handled=handled,
        done={c.domain for c in companies if review_core.is_done(c, handled)},
    )


def keep_list(conn: sqlite3.Connection) -> KeepList:
    return KeepList(repo.keep_rules(conn))


def view_counts(data: ReviewData) -> dict[str, int]:
    return {
        v: len(review_core.select(data.companies, view=v, hidden=data.hidden, marked=data.marked,
                                  done=data.done))
        for v in review_core.VIEWS
    }


def table(data: ReviewData, view: str, query: str, sort: str, descending: bool) -> list[Company]:
    rows = review_core.select(
        data.companies, view=view, query=query, hidden=data.hidden, marked=data.marked, done=data.done
    )
    return review_core.sort(rows, sort, descending)


def company(data: ReviewData, domain: str) -> Company | None:
    return next((c for c in data.companies if c.domain == domain), None)


def load_company(conn: sqlite3.Connection, domain: str) -> tuple[ReviewData, Company | None]:
    data = load(conn, domain=domain)
    return data, company(data, domain)


def mark(conn: sqlite3.Connection, domain: str, key: SubscriptionKey, marked: bool) -> bool:
    """Record an unsubscribe choice. Refused (False) unless the subscription is currently
    shown for review: not kept, offering one-click unsubscribe, and not unsubscribed already."""
    if marked:
        data, found = load_company(conn, domain)
        sub = next((s for s in found.subscriptions if s.key == key), None) if found else None
        if sub is None or not sub.one_click or key in data.handled:
            return False
    repo.set_marked(conn, domain, [key], marked)
    return True


def mark_all(conn: sqlite3.Connection, domain: str, marked: bool) -> int:
    """Tick (or untick) every subscription of a company that can be marked. Returns how many."""
    data, found = load_company(conn, domain)
    if found is None:
        return 0
    keys = [s.key for s in found.subscriptions
            if not marked or (s.one_click and s.key not in data.handled)]
    repo.set_marked(conn, domain, keys, marked)
    return len(keys)


def decide_later(conn: sqlite3.Connection, domain: str, preset: str, today: date | None = None) -> str:
    """Hide a company until a preset date. Returns the date; ValueError for an unknown preset."""
    if preset not in LATER_PRESETS:
        raise ValueError(f"Unknown choice: {preset!r}")
    until = later_until(LATER_PRESETS[preset], today or date.today())
    repo.set_later(conn, domain, until)
    return until


def unmark_unreviewable(conn: sqlite3.Connection) -> int:
    """Clear unsubscribe ticks whose subscription no longer has any reviewable mail
    (now kept, or its key changed). Judged from the actual messages, the same way
    the review page is built, so keep always wins. Call after anything that can
    change which mail is reviewable or how it's keyed (keep rules, your domains)."""
    if not repo.marked_subscriptions(conn):
        return 0
    data = load(conn)
    visible = {s.key for c in data.companies for s in c.subscriptions}
    stale = data.marked - visible
    repo.unmark(conn, stale)
    return len(stale)
