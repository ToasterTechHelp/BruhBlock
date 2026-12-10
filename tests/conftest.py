"""Shared test setup. Guarantees tests never touch real data or Gmail."""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scan  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_from_real_data(tmp_path, monkeypatch):
    """Point every file the app uses at a temp dir and forbid real Gmail logins."""
    monkeypatch.setattr(scan, "DB_FILE", tmp_path / "test.db")
    monkeypatch.setattr(scan, "TOKEN_FILE", tmp_path / "token.json")
    monkeypatch.setattr(scan, "CREDENTIALS_FILE", tmp_path / "credentials.json")

    def no_real_gmail(*args, **kwargs):
        raise RuntimeError("Tests must not connect to Gmail; use a fake service.")

    monkeypatch.setattr(scan, "get_service", no_real_gmail)
    monkeypatch.setattr(scan, "build", no_real_gmail)


@pytest.fixture
def db():
    conn = scan.open_db()
    yield conn
    conn.close()


def fake_message(
    msg_id,
    from_header,
    to="me@example.com",
    *,
    list_unsub="",
    unsub_post="",
    labels=("INBOX", "CATEGORY_PROMOTIONS"),
    hours_ago=1,
    extra_headers=(),
):
    """Build a dict shaped like a Gmail API messages.get(format='metadata') response."""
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
