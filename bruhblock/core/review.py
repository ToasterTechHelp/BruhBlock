"""Filtering and sorting the company table. Pure logic."""

from __future__ import annotations

from collections.abc import Collection

from bruhblock.core.grouping import Company, SubscriptionKey

VIEWS = {
    "review": "To review",
    "new": "New since last visit",
    "promo": "Not transactional",
    "transactional": "Likely transactional",
    "marked": "Marked to unsubscribe",
    "later": "Decide later (hidden)",
}

ONE_CLICK_ORDER = {"all": 2, "some": 1, "none": 0}

SORTS = {
    "count": lambda c: c.count,
    "per_week": lambda c: c.per_week,
    "unread": lambda c: c.pct_unread,
    "last_seen": lambda c: c.last_seen,
    "domain": lambda c: c.domain,
    "written_to": lambda c: c.written_to,
    "transactional": lambda c: c.likely_transactional,
    "one_click": lambda c: ONE_CLICK_ORDER[c.one_click],
    "new": lambda c: c.is_new,
}


def is_done(company: Company, handled: Collection[SubscriptionKey]) -> bool:
    """Every one-click subscription of the company was unsubscribed (or covered by the
    cap). Its other subscriptions can't be unsubscribed, so nothing is left to act on."""
    one_click = [s.key for s in company.subscriptions if s.one_click]
    return bool(one_click) and all(k in handled for k in one_click)


def select(
    companies: list[Company],
    *,
    view: str = "review",
    query: str = "",
    hidden: Collection[str] = (),
    marked: Collection[SubscriptionKey] = (),
    done: Collection[str] = (),
) -> list[Company]:
    """Companies for a view. Hidden (decide later) companies only appear in the 'later'
    view. Done companies appear in none (they're on the Done page)."""
    query = query.strip().lower()
    out = []
    for c in companies:
        if c.domain in done:
            continue
        if (c.domain in hidden) != (view == "later"):
            continue
        if view == "new" and not c.is_new:
            continue
        if view == "promo" and c.likely_transactional:
            continue
        if view == "transactional" and not c.likely_transactional:
            continue
        if view == "marked" and not any(s.key in marked for s in c.subscriptions):
            continue
        if query and query not in c.domain and query not in c.name.lower():
            continue
        out.append(c)
    return out


def sort(companies: list[Company], key: str = "count", descending: bool = True) -> list[Company]:
    fn = SORTS.get(key, SORTS["count"])
    # Ties: busiest first, then alphabetical, so the order is stable.
    ordered = sorted(companies, key=lambda c: (-c.count, c.domain))
    return sorted(ordered, key=fn, reverse=descending)
