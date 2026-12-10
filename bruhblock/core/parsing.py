"""Turn Gmail API message metadata into plain records. Pure logic."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from email.utils import getaddresses, parseaddr

import tldextract

from bruhblock import config

RECIPIENT_HEADERS = ("to", "x-original-to", "delivered-to", "x-forwarded-to")

# Bundled public-suffix list: no network fetch, deterministic results.
_tld = tldextract.TLDExtract(suffix_list_urls=())


@dataclass(frozen=True)
class MessageRecord:
    id: str
    thread_id: str | None
    internal_date: int  # ms since epoch, when Gmail received it
    from_name: str
    from_addr: str  # lowercased
    from_domain: str  # registrable domain: email.shop.co.uk -> shop.co.uk
    recipients: tuple[str, ...]  # lowercased, sorted, from all recipient headers
    list_unsub: str  # raw List-Unsubscribe header
    one_click: bool  # RFC 8058 one-click unsubscribe offered
    labels: tuple[str, ...]
    subject: str
    list_id: str
    auth_results: str  # Gmail's own Authentication-Results header only (see gmail_auth_results)
    raw_headers: str  # JSON list of [name, value], in message order
    parse_version: int


def registrable_domain(host: str) -> str:
    host = host.strip().lower()
    return _tld(host).top_domain_under_public_suffix or host


def is_one_click(list_unsub: str, unsub_post: str) -> bool:
    """RFC 8058 needs the POST header and an https URL in List-Unsubscribe."""
    return "one-click" in unsub_post.lower() and "https://" in list_unsub.lower()


def gmail_auth_results(values: list[str]) -> str:
    """Return Gmail's own Authentication-Results header, or "" if it isn't there.

    Senders and relays can add their own (possibly forged) Authentication-Results
    headers further down, and can even label them "mx.google.com". Gmail adds its
    header at the top, so only the first one is trusted, and only if it is Gmail's.
    """
    if values and values[0].lstrip().lower().startswith("mx.google.com"):
        return values[0]
    return ""


def parse_message(msg: dict) -> MessageRecord:
    raw = [(h["name"], h["value"]) for h in msg.get("payload", {}).get("headers", [])]
    headers: dict[str, list[str]] = defaultdict(list)
    for name, value in raw:
        headers[name.lower()].append(value)

    def first(name: str) -> str:
        return headers[name][0] if headers[name] else ""

    from_name, from_addr = parseaddr(first("from"))
    from_addr = from_addr.strip().lower()

    recipients = sorted(
        {addr.lower() for key in RECIPIENT_HEADERS for _, addr in getaddresses(headers[key]) if addr}
    )
    list_unsub = " ".join(headers["list-unsubscribe"])

    return MessageRecord(
        id=msg["id"],
        thread_id=msg.get("threadId"),
        internal_date=int(msg.get("internalDate", 0)),
        from_name=from_name.strip(),
        from_addr=from_addr,
        from_domain=registrable_domain(from_addr.rpartition("@")[2]),
        recipients=tuple(recipients),
        list_unsub=list_unsub,
        one_click=is_one_click(list_unsub, " ".join(headers["list-unsubscribe-post"])),
        labels=tuple(msg.get("labelIds", [])),
        subject=first("subject"),
        list_id=first("list-id"),
        auth_results=gmail_auth_results(headers["authentication-results"]),
        raw_headers=json.dumps(raw),
        parse_version=config.PARSE_VERSION,
    )


SENT_RECIPIENT_HEADERS = {h.lower() for h in config.SENT_HEADERS}


def sent_recipients(msg: dict) -> tuple[str, ...]:
    """Lowercased addresses a sent message went to (To, Cc, Bcc)."""
    values = [
        h["value"]
        for h in msg.get("payload", {}).get("headers", [])
        if h["name"].lower() in SENT_RECIPIENT_HEADERS
    ]
    return tuple(sorted({addr.strip().lower() for _, addr in getaddresses(values) if "@" in addr}))
