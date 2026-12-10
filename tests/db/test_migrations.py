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
    assert db.execute("PRAGMA user_version").fetchone()[0] == latest
    cols = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
    assert {"id", "from_addr", "list_id", "auth_results", "schema"} <= cols


def test_existing_scan_py_database_is_adopted_with_data_intact():
    config.DB_FILE.parent.mkdir(parents=True)
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(SCAN_PY_SCHEMA)
    old.execute("INSERT INTO messages (id, from_addr, schema) VALUES ('m1', 'a@shop.com', ?)",
                (config.PARSE_VERSION,))
    old.commit()
    old.close()

    conn = connection.connect()
    assert conn.execute("SELECT from_addr FROM messages WHERE id='m1'").fetchone() == ("a@shop.com",)
    assert repo.current_message_ids(conn) == {"m1"}  # no re-scan needed
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 1


def test_migrating_twice_is_a_no_op(db):
    before = db.execute("PRAGMA user_version").fetchone()[0]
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
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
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
