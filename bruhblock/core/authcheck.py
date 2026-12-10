"""Did the sender's email pass DMARC? Pure logic.

DMARC is the check that the domain in the From address really sent the email
(it combines SPF and DKIM). Unsubscribing only for emails that passed it stops a
forged email ("From: yourbank.com", sent by someone else) from making BruhBlock
send an unsubscribe request to a link chosen by the forger.

Only Gmail's own Authentication-Results header is trusted (see
parsing.gmail_auth_results): the stored value is that header or ''.
"""

from __future__ import annotations

import re

from bruhblock.core.parsing import registrable_domain

_COMMENT = re.compile(r"\([^()]*\)")
_DMARC = re.compile(r"^dmarc=(\w+)\b")
_HEADER_FROM = re.compile(r"\bheader\.from=([^\s;]+)")


def _covers(header_from: str, from_domain: str) -> bool:
    """Gmail reports the domain DMARC was checked for, often the parent domain
    (header.from=shop.com for mail from offers.shop.com). It must be the From domain
    or a parent of it, within the same registrable domain (never just "com")."""
    if from_domain != header_from and not from_domain.endswith("." + header_from):
        return False
    return registrable_domain(header_from) == registrable_domain(from_domain)


def dmarc_passed(auth_results: str, from_addr: str) -> bool:
    """True only if Gmail's own verdict is dmarc=pass for the From address's domain.
    Verdicts inside comments (e.g. the ARC summary of a forwarding hop) don't count."""
    if not auth_results.lstrip().lower().startswith("mx.google.com"):
        return False  # empty or not Gmail's: untrusted
    from_domain = from_addr.rpartition("@")[2].strip().lower()
    if not from_domain:
        return False
    text = _COMMENT.sub(" ", auth_results.lower())
    for clause in text.split(";"):
        clause = " ".join(clause.split())
        verdict = _DMARC.match(clause)
        if not verdict:
            continue
        header_from = _HEADER_FROM.search(clause)
        return verdict.group(1) == "pass" and header_from is not None and _covers(header_from.group(1), from_domain)
    return False
