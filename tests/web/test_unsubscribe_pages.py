"""Smoke tests: the Phase 2 pages render with real data and refuse bad requests."""

import pytest
from fastapi.testclient import TestClient

from bruhblock.db import connection
from bruhblock.services import unsubscriber
from bruhblock.web.app import create_app
from tests.services.phase2_helpers import SyncRunner, key, mail, setup, tick


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(unsubscriber, "post_one_click",
                        lambda r: unsubscriber.Outcome(r.item_id, True, 200, "Sent (HTTP 200)."))
    with TestClient(create_app(check_account=False), base_url="http://127.0.0.1:8765") as c:
        c.headers["X-CSRF-Token"] = c.app.state.templates.env.globals["csrf_token"]
        c.app.state.actions = SyncRunner()
        yield c


@pytest.fixture
def ticked(client):
    conn = connection.connect(run_migrations=False)
    setup(conn, mail(1), mail(2, "spoof@shop.com", verdict="fail"))
    ids = tick(conn, key(), key("spoof@shop.com"))
    yield conn, ids
    conn.close()


def test_confirm_page_shows_the_plan(client, ticked):
    page = client.get("/unsubscribe").text
    assert "1 unsubscribe request</strong>" in page and "DMARC" in page and "u.shop.com" in page
    assert "2 subscriptions ticked" in client.get("/unsubscribe/bar").text


def test_unticked_trash_box_shows_the_plain_button(client, ticked):
    _, ids = ticked
    r = client.post("/unsubscribe/trash-preview", data={"subs": ids, "trash": 0})
    assert "Unsubscribe from 1" in r.text


def test_run_then_done_page(client, ticked):
    conn, ids = ticked
    r = client.post("/unsubscribe/run", data={"subs": ids})
    assert r.headers.get("HX-Redirect") == "/done"
    done = client.get("/done").text
    assert "Unsubscribed" in done and "Skipped" in done and "Retry" in done
    assert "subscriptions ticked" not in client.get("/unsubscribe/bar").text


def test_run_with_trash_needs_a_finished_preview(client, ticked):
    _, ids = ticked
    r = client.post("/unsubscribe/run", data={"subs": ids, "trash": 1})
    assert r.status_code == 422 and "preview" in r.text


def test_undo_of_unknown_run_is_refused(client):
    assert client.post("/undo/999").status_code == 422
    assert client.post("/resume/999").status_code == 422
