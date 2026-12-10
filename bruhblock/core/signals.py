"""Review signals for a company's mail. Pure logic.

"Likely transactional" is only a suggestion shown on the page; nothing acts on it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

DAY_MS = 86_400_000

# Words typical of receipts, shipping, security and account mail.
TRANSACTIONAL_SUBJECT = re.compile(
    r"\b(receipt|your order|order (?:#|no\.?|number|confirm\w*|status|update)|has shipped|"
    r"shipped|shipping (?:confirmation|update)|out for delivery|delivered|tracking|"
    r"password|statement|invoice|payment|verification|verify|security (?:alert|code)|"
    r"sign[- ]?in|log[- ]?in|one[- ]time (?:code|passcode)|account (?:alert|activity))\b",
    re.IGNORECASE,
)


def emails_per_week(dates_ms: Iterable[int], now_ms: int, window_days: int) -> float:
    """Emails per week over the last `window_days`."""
    start = now_ms - window_days * DAY_MS
    recent = sum(1 for d in dates_ms if d >= start)
    return recent / (window_days / 7)


def pct_unread(label_sets: Sequence[Iterable[str]]) -> float:
    if not label_sets:
        return 0.0
    unread = sum(1 for labels in label_sets if "UNREAD" in labels)
    return 100.0 * unread / len(label_sets)


def looks_transactional(subject: str, has_unsub: bool, labels: Iterable[str], written_to: bool) -> bool:
    """One message: no unsubscribe header, a receipt-like subject, or an Updates-tab
    message from a sender you've written to."""
    if not has_unsub:
        return True
    if TRANSACTIONAL_SUBJECT.search(subject or ""):
        return True
    return written_to and "CATEGORY_UPDATES" in labels


def likely_transactional(flags: Sequence[bool], share: float) -> bool:
    """A company is likely transactional if at least `share` of its messages look it."""
    return bool(flags) and sum(flags) / len(flags) >= share
