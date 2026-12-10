import sqlite3

import pytest

from bruhblock import config
from bruhblock.core.parsing import parse_message
from bruhblock.db import connection, repo
from tests.fakes.factories import fake_message

# The exact table the original scan.py created (after its v2 upgrade).
SCAN_PY_SCHEMA = """
CREATE TABLE messages (
    id TEXT PRIMARY KEY, thread_id TEXT, internal_date INTEGER, from_name TEXT,
    from_addr TEXT, from_domain TEXT, recipients TEXT, list_unsub TEXT, one_click INTEGER,
    labels TEXT, subject TEXT, list_id TEXT, auth_results TEXT, schema INTEGER
);
CREATE INDEX idx_date ON messages(internal_date);
"""


def test_fresh_database_gets_latest_version(db):
    latest = connection.migrations()[-1][0]
    assert connection.schema_version(db) == latest
    cols = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
    assert {"id", "from_addr", "list_id", "auth_results", "schema"} <= cols


def scan_py_database(rows):
    """A database exactly as the final scan.py left it: (id, auth_results, schema) rows."""
    config.DB_FILE.parent.mkdir(parents=True)
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(SCAN_PY_SCHEMA)
    old.executemany(
        "INSERT INTO messages (id, from_addr, auth_results, schema) VALUES (?, 'a@shop.com', ?, ?)", rows
    )
    old.commit()
    old.close()
    return connection.connect()


def test_existing_scan_py_database_is_adopted_with_data_intact():
    conn = scan_py_database([("m1", "mx.google.com; dmarc=pass", 2)])
    assert conn.execute("SELECT from_addr FROM messages WHERE id='m1'").fetchone() == ("a@shop.com",)
    assert repo.current_message_ids(conn) == {"m1"}  # upgraded locally, no re-fetch
    assert connection.schema_version(conn) == connection.migrations()[-1][0]


def test_migration_002_applies_trusted_auth_rule_without_refetching():
    gmail = "mx.google.com; dkim=pass; dmarc=pass"
    conn = scan_py_database([
        ("single", gmail, 2),
        ("forwarded", gmail + "\nmx.cloudflare.net; dmarc=pass", 2),
        ("forged-below", "relay.example; dmarc=fail\nmx.google.com; dmarc=pass", 2),
        ("folded", gmail + "\n  dmarc=pass", 2),  # ambiguous split: keep for re-fetch
        ("very-old", "", None),
    ])
    rows = dict(conn.execute("SELECT id, auth_results FROM messages"))
    assert rows["single"] == gmail
    assert rows["forwarded"] == gmail
    assert rows["forged-below"] == ""
    assert repo.current_message_ids(conn) == {"single", "forwarded", "forged-below"}


def test_migrating_twice_is_a_no_op(db):
    before = connection.schema_version(db)
    assert connection.migrate(db) == before


def test_failed_migration_rolls_back(tmp_path):
    mig = tmp_path / "migs"
    mig.mkdir()
    (mig / "001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
    (mig / "002_bad.sql").write_text("CREATE TABLE b (x INTEGER); THIS IS NOT SQL;")
    conn = sqlite3.connect(tmp_path / "t.db")
    with pytest.raises(sqlite3.Error):
        connection.migrate(conn, mig)
    conn.rollback()
    assert connection.schema_version(conn) == 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"a"}


def test_migration_numbering_gaps_are_rejected(tmp_path):
    (tmp_path / "001_a.sql").write_text("")
    (tmp_path / "003_c.sql").write_text("")
    with pytest.raises(RuntimeError):
        connection.migrations(tmp_path)


def test_old_parse_version_rows_are_refetched(db):
    repo.save_messages(db, [parse_message(fake_message("new"))])
    db.execute("INSERT INTO messages (id, schema) VALUES ('old', ?)", (config.PARSE_VERSION - 1,))
    assert repo.current_message_ids(db) == {"new"}


def test_save_is_idempotent(db):
    rec = parse_message(fake_message(1))
    repo.save_messages(db, [rec])
    repo.save_messages(db, [rec])
    assert repo.count_messages(db) == 1


def test_backup_is_made_before_migrating_an_existing_database():
    conn = scan_py_database([("m1", "", 3)])
    backups = sorted(config.DB_FILE.parent.glob("backup-before-migration-*.db"))
    assert [b.name for b in backups] == ["backup-before-migration-001.db"]
    copy = sqlite3.connect(backups[0])
    assert copy.execute("SELECT id FROM messages").fetchall() == [("m1",)]
    copy.close()
    conn.close()


def test_no_backup_for_a_new_database(db):
    assert not list(config.DB_FILE.parent.glob("backup-*.db"))


def test_sent_recipients_count_each_message_once(db):
    repo.save_sent(db, [("s1", 100, ["a@shop.com", "a@shop.com", "b@x.org"]), ("s2", 300, ["a@shop.com"])])
    repo.save_sent(db, [("s1", 100, ["a@shop.com"])])
    rows = {r[0]: (r[1], r[2]) for r in db.execute("SELECT address, count, last_date FROM sent_recipients")}
    assert rows == {"a@shop.com": (2, 300), "b@x.org": (1, 100)}
    assert repo.written_to_addresses(db) == {"a@shop.com", "b@x.org"}
