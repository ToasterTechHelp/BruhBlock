from datetime import date

import pytest

from bruhblock.core import signals
from bruhblock.core.decisions import later_active, later_until

DAY = signals.DAY_MS
NOW = 1_000 * DAY


def test_emails_per_week_counts_only_the_window():
    dates = [NOW - d * DAY for d in (1, 10, 50, 89, 91, 300)]
    assert signals.emails_per_week(dates, NOW, 90) == pytest.approx(4 / (90 / 7))


def test_pct_unread():
    assert signals.pct_unread([("UNREAD", "INBOX"), ("INBOX",), (), ("UNREAD",)]) == 50
    assert signals.pct_unread([]) == 0


@pytest.mark.parametrize("subject, has_unsub, labels, written, expected", [
    ("Big sale this weekend", True, (), False, False),
    ("Your account statement is ready", True, (), False, True),
    ("Your order #123 has shipped", True, (), False, True),
    ("Reset your password", True, (), False, True),
    ("Weekly digest", False, (), False, True),  # no unsubscribe header
    ("Weekly digest", True, ("CATEGORY_UPDATES",), True, True),  # Updates tab + written to
    ("Weekly digest", True, ("CATEGORY_UPDATES",), False, False),
])
def test_looks_transactional(subject, has_unsub, labels, written, expected):
    assert signals.looks_transactional(subject, has_unsub, labels, written) is expected


def test_likely_transactional_needs_share_of_messages():
    assert signals.likely_transactional([True, True, False, False], 0.5)
    assert not signals.likely_transactional([True, False, False], 0.5)
    assert not signals.likely_transactional([], 0.5)


def test_decide_later_hides_until_the_date_then_expires():
    today = date(2026, 3, 1)
    until = later_until(7, today)
    assert until == "2026-03-08"
    assert later_active(until, today)
    assert later_active(until, date(2026, 3, 7))
    assert not later_active(until, date(2026, 3, 8))  # reappears on the date
    assert not later_active(None, today)
    assert not later_active("garbage", today)
