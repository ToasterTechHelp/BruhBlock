"""Which ticked subscriptions get an unsubscribe request, and with which link. Pure logic.

Checked again at send time against the actual cached emails, not just the tick:
keep rules, one-click offered in the newest email, DMARC passed for it, and the
per-sender cap. Each subscription uses its newest email's link, because links in
old emails can expire.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from bruhblock.core.addresses import is_own
from bruhblock.core.authcheck import dmarc_passed
from bruhblock.core.grouping import SubscriptionKey, subscription_key
from bruhblock.core.keep import KeepList
from bruhblock.core.parsing import MessageRecord, registrable_domain

SEND = "send"
SKIPPED = "skipped"
COVERED = "covered"

_BRACKETED = re.compile(r"<([^<>]*)>")


def one_click_url(list_unsub: str) -> str:
    """The https link in a List-Unsubscribe header, or '' if there is no usable one.

    The header lists links in angle brackets, e.g. `<mailto:...>, <https://...>`.
    Whitespace inside the brackets comes from line folding and is removed.
    """
    for raw in _BRACKETED.findall(list_unsub):
        url = "".join(raw.split())
        if url.lower().startswith("https://") and safe_url_parts(url):
            return url
    return ""


def safe_url_parts(url: str) -> tuple[str, int, str] | None:
    """(host, port, path with query) for an https URL without a user name or password,
    or None if it isn't one."""
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or not parts.hostname or parts.username or parts.password:
        return None
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return parts.hostname.lower(), port, path


@dataclass(frozen=True)
class Ticked:
    id: int  # subscriptions.id
    key: SubscriptionKey


@dataclass(frozen=True)
class Planned:
    sub_id: int
    key: SubscriptionKey
    state: str  # SEND, SKIPPED or COVERED
    reason: str = ""  # why it's skipped or covered
    url: str = ""
    message_id: str = ""  # the email whose link is used
    message_date: int = 0


def newest_by_key(
    messages: Iterable[MessageRecord], account: str, own_domains: tuple[str, ...]
) -> dict[SubscriptionKey, MessageRecord]:
    newest: dict[SubscriptionKey, MessageRecord] = {}
    for m in messages:
        key = subscription_key(m, account, own_domains)
        if key not in newest or m.internal_date > newest[key].internal_date:
            newest[key] = m
    return newest


def _check(t: Ticked, m: MessageRecord | None, keep: KeepList, account: str,
           own_domains: tuple[str, ...]) -> Planned:
    def skip(reason: str) -> Planned:
        return Planned(t.id, t.key, SKIPPED, reason, message_id=m.id if m else "")

    sender_domain = registrable_domain(t.key.sender.rpartition("@")[2])
    if keep.is_kept(t.key.sender, sender_domain, [t.key.alias] if t.key.alias else []):
        return skip("On your Keep list.")
    if m is None:
        return skip("No cached email for it (scan again).")
    if keep.is_kept(m.from_addr, m.from_domain, m.recipients):
        return skip("Its newest email is on your Keep list.")
    if is_own(t.key.sender, account, own_domains):
        return skip("That's one of your own addresses.")
    url = one_click_url(m.list_unsub)
    if not m.one_click or not url:
        return skip("Its newest email has no one-click unsubscribe.")
    if not dmarc_passed(m.auth_results, m.from_addr):
        return skip("Gmail couldn't confirm the email really came from that sender (DMARC didn't pass).")
    return Planned(t.id, t.key, SEND, url=url, message_id=m.id, message_date=m.internal_date)


def plan(
    ticked: Iterable[Ticked],
    messages: Iterable[MessageRecord],
    keep: KeepList,
    account: str,
    own_domains: tuple[str, ...],
    cap: int,
) -> list[Planned]:
    """Decide each ticked subscription. `messages` = cached emails of the ticked senders.

    Cap: if more than `cap` subscriptions of one sender + alias would be sent (a
    sender that changes List-Id per campaign), only the `cap` with the newest
    emails are; the rest are COVERED: one sender honoring an unsubscribe usually
    stops all of them, and old links have often expired.
    """
    newest = newest_by_key(messages, account, own_domains)
    planned = [_check(t, newest.get(t.key), keep, account, own_domains) for t in ticked]

    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, p in enumerate(planned):
        if p.state == SEND:
            groups[(p.key.sender, p.key.alias)].append(i)
    for indexes in groups.values():
        indexes.sort(key=lambda i: planned[i].message_date, reverse=True)
        for i in indexes[cap:]:
            p = planned[i]
            planned[i] = Planned(p.sub_id, p.key, COVERED,
                                 f"Covered: {cap} newer lists from the same sender and address were sent.",
                                 message_id=p.message_id, message_date=p.message_date)
    return planned
