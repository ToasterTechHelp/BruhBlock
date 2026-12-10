"""Which recipient addresses are yours, and which alias a message was sent to. Pure logic.

Each message lists both your Gmail address (Delivered-To) and, for mail through
your catch-all domain, the alias the company used (To / X-Original-To). The
alias is what identifies a subscription, so it wins over the Gmail address.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

FREEMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"}
SUGGEST_MIN_NAMES = 5  # a catch-all domain receives mail at many different names
SUGGEST_MAX_RECIPIENTS = 3  # ignore group emails, where everyone's domain shows up


def domain_of(address: str) -> str:
    return address.rpartition("@")[2].lower()


def parse_domains(text: str) -> tuple[str, ...]:
    """'a.com, @b.com\\nc.com' -> ('a.com', 'b.com', 'c.com'). Junk without a dot is dropped."""
    parts = text.replace(",", " ").split()
    found = {p.strip().lstrip("@").lower() for p in parts}
    return tuple(sorted(d for d in found if "." in d and "@" not in d))


def is_own(address: str, account: str, own_domains: Iterable[str]) -> bool:
    if account and address == account:
        return True
    domain = domain_of(address)
    return any(domain == d or domain.endswith("." + d) for d in own_domains)


def alias_for(recipients: Iterable[str], account: str, own_domains: Iterable[str]) -> str:
    """The address of yours this message was sent to; '' if none of them is listed.

    Prefers a custom-domain alias over the Gmail address. If several aliases are
    listed (rare), the first alphabetically is used so the result is stable.
    """
    own_domains = tuple(own_domains)
    own = sorted(r for r in recipients if is_own(r, account, own_domains))
    custom = [r for r in own if r != account]
    return (custom or own or [""])[0]


def suggest_own_domains(recipient_lists: Iterable[Iterable[str]], account: str) -> list[str]:
    """Guess your catch-all domain(s): domains that receive mail at many different names."""
    names: dict[str, set[str]] = defaultdict(set)
    skip = FREEMAIL | ({domain_of(account)} if account else set())
    for recipients in recipient_lists:
        recipients = list(recipients)
        if len(recipients) > SUGGEST_MAX_RECIPIENTS:
            continue
        for r in recipients:
            local, _, domain = r.rpartition("@")
            if local and domain and domain not in skip:
                names[domain].add(local)
    found = [d for d, n in names.items() if len(n) >= SUGGEST_MIN_NAMES]
    return sorted(found, key=lambda d: (-len(names[d]), d))


OWNER_SHARE = 0.5  # your Gmail address is on (nearly) every message via Delivered-To


def share_listing(address: str, recipient_lists: list[list[str]]) -> float:
    """Share of messages whose recipients include `address`."""
    if not recipient_lists:
        return 0.0
    return sum(1 for r in recipient_lists if address in r) / len(recipient_lists)


def on_most_messages(address: str, recipient_lists: list[list[str]]) -> bool:
    """True for your Gmail address: it's on (nearly) every message via Delivered-To."""
    return share_listing(address, recipient_lists) >= OWNER_SHARE


def owner_problem(email: str, stored: str | None, recipient_lists: list[list[str]]) -> str | None:
    """Why `email` must not be adopted as the account owning this cache, or None if it may.

    Once an account is stored, only it is accepted (recipient_lists is then unused).
    Before that (a cache from an older version), the address has to appear on most
    cached messages.
    """
    if stored:
        if email != stored:
            return f"You signed in as {email}, but BruhBlock's data belongs to {stored}."
        return None
    if recipient_lists and not on_most_messages(email, recipient_lists):
        return f"You signed in as {email}, but most cached mail wasn't sent to that address."
    return None
