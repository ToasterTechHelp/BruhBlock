import pytest

import scan
from conftest import fake_message

ONE_CLICK = "List-Unsubscribe=One-Click"


def row(msg):
    """parse_message as a dict keyed by column name."""
    cols = ["id", "thread_id", "internal_date", "from_name", "from_addr", "from_domain",
            "recipients", "list_unsub", "one_click", "labels", "subject", "list_id",
            "auth_results", "schema"]
    return dict(zip(cols, scan.parse_message(msg)))


# ---------------------------------------------------------------- safety guards


def test_tests_cannot_reach_real_gmail():
    with pytest.raises(RuntimeError):
        scan.get_service()


def test_tests_use_temp_database(tmp_path):
    assert scan.DB_FILE.parent == tmp_path


# ---------------------------------------------------------------- one-click detection


def test_one_click_requires_post_header_and_https_url():
    m = fake_message(1, "Shop <a@shop.com>", list_unsub="<https://shop.com/u>", unsub_post=ONE_CLICK)
    assert row(m)["one_click"] == 1


def test_no_one_click_without_post_header():
    m = fake_message(1, "Shop <a@shop.com>", list_unsub="<https://shop.com/u>")
    assert row(m)["one_click"] == 0


def test_no_one_click_with_only_mailto():
    m = fake_message(1, "Shop <a@shop.com>", list_unsub="<mailto:u@shop.com>", unsub_post=ONE_CLICK)
    assert row(m)["one_click"] == 0


def test_no_one_click_over_plain_http():
    m = fake_message(1, "Shop <a@shop.com>", list_unsub="<http://shop.com/u>", unsub_post=ONE_CLICK)
    assert row(m)["one_click"] == 0


@pytest.mark.parametrize(
    "list_unsub, one_click, expected",
    [
        ("<https://x.com/u>", 1, "one-click"),
        ("<https://x.com/u>, <mailto:u@x.com>", 0, "link+mailto"),
        ("<mailto:u@x.com>", 0, "mailto"),
        ("<https://x.com/u>", 0, "web link"),
        ("", 0, "none"),
    ],
)
def test_unsub_method(list_unsub, one_click, expected):
    assert scan.strip_markup(scan.unsub_method(list_unsub, one_click)) == expected


# ---------------------------------------------------------------- parsing


def test_sender_is_lowercased_and_grouped_by_registrable_domain():
    r = row(fake_message(1, '"Deals" <Deals@Email.Shop.CO.UK>'))
    assert r["from_addr"] == "deals@email.shop.co.uk"
    assert r["from_domain"] == "shop.co.uk"
    assert r["from_name"] == "Deals"


def test_recipients_collected_from_all_headers_for_catch_all():
    m = fake_message(
        1, "a@shop.com", to="Alias <OneZo@MyDomain.com>, other@x.com",
        extra_headers=[("Delivered-To", "me@gmail.com"), ("X-Original-To", "onezo@mydomain.com")],
    )
    assert row(m)["recipients"].split(",") == ["me@gmail.com", "onezo@mydomain.com", "other@x.com"]


def test_list_id_and_auth_results_saved():
    m = fake_message(1, "a@shop.com", extra_headers=[
        ("List-Id", "<promo.shop.com>"),
        ("Authentication-Results", "mx.google.com; dkim=pass; dmarc=pass"),
    ])
    r = row(m)
    assert r["list_id"] == "<promo.shop.com>"
    assert "dmarc=pass" in r["auth_results"]
    assert r["schema"] == scan.SCHEMA_VERSION


def test_missing_headers_do_not_crash():
    r = row({"id": "1", "payload": {"headers": []}})
    assert r["from_addr"] == "" and r["one_click"] == 0


# ---------------------------------------------------------------- storage


def test_save_is_idempotent(db):
    m = fake_message(1, "a@shop.com")
    scan.save(db, [m])
    scan.save(db, [m])
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1


def test_old_schema_database_is_upgraded(tmp_path):
    import sqlite3
    conn = sqlite3.connect(scan.DB_FILE)
    conn.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, thread_id TEXT, internal_date INTEGER,"
                 " from_name TEXT, from_addr TEXT, from_domain TEXT, recipients TEXT, list_unsub TEXT,"
                 " one_click INTEGER, labels TEXT, subject TEXT)")
    conn.execute("INSERT INTO messages (id) VALUES ('old')")
    conn.commit()
    conn.close()

    conn = scan.open_db()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    assert {"list_id", "auth_results", "schema"} <= cols
    # Old rows have no schema version, so the scanner will re-fetch them.
    assert conn.execute("SELECT schema FROM messages WHERE id='old'").fetchone()[0] is None


# ---------------------------------------------------------------- fetching with a fake Gmail


class FakeBatch:
    def __init__(self, callback, fail_ids):
        self.callback, self.fail_ids, self.items = callback, fail_ids, []

    def add(self, request, request_id):
        self.items.append(request_id)

    def execute(self):
        for mid in self.items:
            if self.fail_ids.get(mid, 0) > 0:
                self.fail_ids[mid] -= 1
                self.callback(mid, None, Exception("rate limited"))
            else:
                self.callback(mid, fake_message(mid, f"s{mid}@shop.com"), None)


class FakeService:
    """Stands in for the Gmail client: messages.get returns fake messages."""

    def __init__(self, fail_ids=None):
        self.fail_ids = dict(fail_ids or {})

    def new_batch_http_request(self, callback):
        return FakeBatch(callback, self.fail_ids)

    def users(self):
        return self

    def messages(self):
        return self

    def get(self, **kwargs):
        return None


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(scan.time, "sleep", lambda s: None)


def test_fetch_saves_every_message(db, fast):
    ids = [str(i) for i in range(60)]
    scan.fetch_metadata(FakeService(), db, ids)
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 60


def test_fetch_retries_rate_limited_messages(db, fast):
    scan.fetch_metadata(FakeService(fail_ids={"3": 2, "7": 1}), db, [str(i) for i in range(10)])
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 10


def test_fetch_gives_up_on_permanently_failing_message(db, fast):
    scan.fetch_metadata(FakeService(fail_ids={"5": 999}), db, [str(i) for i in range(10)])
    saved = {r[0] for r in db.execute("SELECT id FROM messages")}
    assert "5" not in saved and len(saved) == 9
