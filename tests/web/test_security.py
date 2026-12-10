import pytest
from fastapi.testclient import TestClient

from bruhblock.web import security
from bruhblock.web.app import create_app

T = "secret-token"


@pytest.mark.parametrize("method, host, origin, csrf, allowed", [
    ("GET", "127.0.0.1:8765", None, None, True),
    ("GET", "localhost:8765", None, None, True),
    ("GET", "evil.example.com", None, None, False),  # DNS rebinding
    ("GET", "127.0.0.1.evil.example.com", None, None, False),
    ("POST", "127.0.0.1:8765", None, T, True),
    ("POST", "127.0.0.1:8765", "http://127.0.0.1:8765", T, True),
    ("POST", "127.0.0.1:8765", None, None, False),  # no CSRF token
    ("POST", "127.0.0.1:8765", None, "wrong", False),
    ("POST", "127.0.0.1:8765", "https://evil.example.com", T, False),  # cross-site
    ("POST", "evil.example.com", None, T, False),
    ("POST", "127.0.0.1:8765", "http://localhost:3000", T, False),  # another local app
    ("POST", "127.0.0.1:8765", "null", T, False),
])
def test_check(method, host, origin, csrf, allowed):
    assert (security.check(method, host, origin, csrf, T) is None) is allowed


@pytest.fixture
def client():
    with TestClient(create_app(check_account=False), base_url="http://127.0.0.1:8765") as c:
        yield c


def csrf(client):
    return client.app.state.templates.env.globals["csrf_token"]


def test_pages_render(client):
    for path in ("/", "/table", "/keep", "/status", "/company/shop.com", "/unsubscribe", "/done",
                 "/done/body", "/unsubscribe/bar"):
        assert client.get(path).status_code == 200, path


def test_actions_need_the_csrf_token(client):
    assert client.post("/keep", data={"level": "domain", "value": "shop.com"}).status_code == 403
    ok = client.post("/keep", data={"level": "domain", "value": "shop.com"},
                     headers={"X-CSRF-Token": csrf(client)})
    assert ok.status_code == 200 and ok.headers["HX-Trigger"] == "review-changed"


def test_foreign_host_is_refused(client):
    assert client.get("/", headers={"Host": "evil.example.com"}).status_code == 403


def test_invalid_keep_value_is_rejected(client):
    r = client.post("/keep", data={"level": "sender", "value": "nope"},
                    headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code == 422


@pytest.mark.parametrize("path, data", [
    ("/scan/inbox_scan", {}), ("/connect", {}), ("/mark-all", {"company": "shop.com", "marked": 1}),
    ("/mark", {"company": "shop.com", "sender": "a@shop.com", "marked": 1}),
    ("/settings/domains", {"domains": "example.net"}), ("/later", {"company": "a.com", "preset": "1 week"}),
    ("/unsubscribe/run", {"subs": 1}), ("/unsubscribe/trash-preview", {"subs": 1, "trash": 1}),
    ("/retry", {"subs": 1}), ("/undo/1", {}), ("/resume/1", {}),
])
def test_every_action_needs_the_csrf_token(client, path, data):
    assert client.post(path, data=data).status_code == 403
