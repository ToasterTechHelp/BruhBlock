"""Gmail searches for trashing, and the in-code check of what they return. Pure logic.

The search is only a first filter: Gmail's `from:` also matches display names and
partial addresses. Every message it returns is checked again here against the
exact sender, the subscription's alias, the Keep list and the labels, so the
search can never widen what gets trashed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from bruhblock.core.addresses import alias_for
from bruhblock.core.keep import KeepList

# Never trashed: starred and Important mail (user's choice: no override), and
# anything already in Trash, or your own sent mail and drafts.
PROTECTED_LABELS = frozenset({"STARRED", "IMPORTANT", "TRASH", "SENT", "DRAFT", "SPAM"})
EXCLUSIONS = "-is:starred -is:important -in:sent -in:drafts -in:chats"

_SAFE_ADDRESS = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z0-9-]+$")


def sender_query(sender: str) -> str:
    """All-time Gmail search for one sender's mail, minus protected mail.
    Raises ValueError for an address that can't be searched safely."""
    sender = sender.strip().lower()
    if not _SAFE_ADDRESS.match(sender):
        raise ValueError(f"Can't search for this address safely: {sender!r}")
    return f'from:"{sender}" {EXCLUSIONS}'


@dataclass(frozen=True)
class Found:
    """A message a sender search returned, with the headers needed to check it."""
    id: str
    from_addr: str
    from_domain: str
    recipients: tuple[str, ...]
    labels: tuple[str, ...]
    subject: str = ""
    internal_date: int = 0


def exclusion_reason(
    m: Found,
    pairs: frozenset[tuple[str, str]],
    keep: KeepList,
    account: str,
    own_domains: tuple[str, ...],
) -> str:
    """Why `m` must not be trashed, or '' if it may be. `pairs` = chosen (sender, alias)."""
    if not any(m.from_addr == sender for sender, _ in pairs):
        return "different sender"
    if (m.from_addr, alias_for(m.recipients, account, own_domains)) not in pairs:
        return "sent to a different address of yours"
    if keep.is_kept(m.from_addr, m.from_domain, m.recipients):
        return "kept"
    if PROTECTED_LABELS.intersection(m.labels):
        return "starred, Important or already in Trash"
    return ""
