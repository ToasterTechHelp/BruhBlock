"""Builders for fake Gmail API data. Never real mail."""

from __future__ import annotations

import time

ONE_CLICK_POST = "List-Unsubscribe=One-Click"


def fake_message(
    msg_id,
    from_header="Shop <deals@shop.com>",
    to="me@example.com",
    *,
    list_unsub="",
    unsub_post="",
    labels=("INBOX", "CATEGORY_PROMOTIONS"),
    hours_ago=1,
    extra_headers=(),
):
    """A dict shaped like a Gmail messages.get(format='metadata') response."""
    headers = [
        {"name": "From", "value": from_header},
        {"name": "To", "value": to},
        {"name": "Subject", "value": f"Subject {msg_id}"},
    ]
    if list_unsub:
        headers.append({"name": "List-Unsubscribe", "value": list_unsub})
    if unsub_post:
        headers.append({"name": "List-Unsubscribe-Post", "value": unsub_post})
    headers.extend({"name": n, "value": v} for n, v in extra_headers)
    return {
        "id": str(msg_id),
        "threadId": f"t{msg_id}",
        "internalDate": str(int((time.time() - hours_ago * 3600) * 1000)),
        "labelIds": list(labels),
        "payload": {"headers": headers},
    }
