"""Keep rules and how they match. Pure logic.

Keep always wins: a message matching any rule is kept, whatever else was chosen.
Levels:
  domain  the sender's registrable domain (keeping shop.com covers news.shop.com)
  sender  one exact sender address
  alias   one of your own addresses: protects mail sent to it by any company
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from email.utils import parseaddr

from bruhblock.core.parsing import registrable_domain

LEVELS = ("domain", "sender", "alias")


@dataclass(frozen=True)
class KeepRule:
    level: str
    value: str
    note: str = ""
    id: int | None = None


def normalize(level: str, value: str) -> str:
    """Canonical form of a rule value; raises ValueError if it can't be a valid rule."""
    if level not in LEVELS:
        raise ValueError(f"Unknown keep level: {level!r}")
    value = value.strip().lower()
    if level == "domain":
        value = value.lstrip("@").rpartition("@")[2]  # accept a full address too
        if "." not in value or " " in value:
            raise ValueError(f"Not a domain: {value!r}")
        return registrable_domain(value)
    address = parseaddr(value)[1].lower()
    local, _, domain = address.rpartition("@")
    if not local or "." not in domain:
        raise ValueError(f"Not an email address: {value!r}")
    return address


class KeepList:
    def __init__(self, rules: Iterable[KeepRule] = ()):
        self.rules = list(rules)
        self._by_level: dict[str, dict[str, KeepRule]] = {level: {} for level in LEVELS}
        for rule in self.rules:
            self._by_level[rule.level][rule.value] = rule

    def match(self, from_addr: str, from_domain: str, recipients: Iterable[str]) -> KeepRule | None:
        """The rule that keeps this message, or None. Any matching level keeps it."""
        if rule := self._by_level["domain"].get(from_domain):
            return rule
        if rule := self._by_level["sender"].get(from_addr):
            return rule
        aliases = self._by_level["alias"]
        for r in recipients:
            if rule := aliases.get(r):
                return rule
        return None

    def is_kept(self, from_addr: str, from_domain: str, recipients: Iterable[str]) -> bool:
        return self.match(from_addr, from_domain, recipients) is not None
