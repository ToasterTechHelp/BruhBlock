import pytest

from bruhblock import config
from bruhblock.core.parsing import parse_message
from bruhblock.db import repo
from bruhblock.gmail.client import GmailAccessError
from bruhblock.gmail.pacing import budget_interval
from bruhblock.services import scanner
from tests.fakes.factories import fake_message
from tests.fakes.fake_gmail import FakeGmailClient

no_sleep = {"sleep": lambda s: None}


def ids(n):
    return [str(i) for i in range(n)]


def test_fetch_saves_every_message_in_batches(db):
    client = FakeGmailClient.with_ids(ids(60))
    scanner.fetch_metadata(client, db, ids(60), **no_sleep)
    assert repo.count_messages(db) == 60
    assert all(len(b) <= config.BATCH_SIZE for b in client.batches)


def test_rate_limited_messages_are_retried(db):
    client = FakeGmailClient.with_ids(ids(10), fail_counts={"3": 2, "7": 1})
    progress = scanner.fetch_metadata(client, db, ids(10), **no_sleep)
    assert repo.count_messages(db) == 10
    assert progress.done == 10 and progress.gave_up == 0


def test_gives_up_on_permanently_failing_message(db):
    client = FakeGmailClient.with_ids(ids(10), fail_counts={"5": 999})
    progress = scanner.fetch_metadata(client, db, ids(10), **no_sleep)
    assert "5" not in repo.current_message_ids(db)
    assert progress.gave_up == 1 and repo.count_messages(db) == 9


def test_deleted_messages_count_as_done(db):
    client = FakeGmailClient.with_ids(ids(3))
    progress = scanner.fetch_metadata(client, db, ["0", "1", "2", "gone"], **no_sleep)
    assert progress.done == 4 and repo.count_messages(db) == 3


def test_pacing_slows_after_rate_limit(db):
    waits = []
    client = FakeGmailClient.with_ids(ids(50), fail_counts={"0": 1})
    scanner.fetch_metadata(client, db, ids(50), sleep=waits.append, clock=lambda: 0.0)
    assert waits[0] == budget_interval() * config.PACE_SLOWDOWN


def test_pacing_does_not_slow_for_non_rate_limit_failures(db):
    waits = []
    client = FakeGmailClient.with_ids(ids(50), fail_counts={"0": 1}, rate_limit=False)
    scanner.fetch_metadata(client, db, ids(50), sleep=waits.append, clock=lambda: 0.0)
    assert waits[0] == budget_interval()  # already at the budget pace


def test_fatal_error_stops_scan_but_keeps_earlier_batches(db):
    client = FakeGmailClient.with_ids(ids(60), fatal_on="30")
    with pytest.raises(GmailAccessError):
        scanner.fetch_metadata(client, db, ids(60), **no_sleep)
    assert repo.count_messages(db) >= config.BATCH_SIZE  # first batch was saved
    assert len(client.batches) == 2  # stopped right away, no retries


def test_progress_callback_reports(db):
    seen = []
    scanner.fetch_metadata(FakeGmailClient.with_ids(ids(30)), db, ids(30),
                           on_progress=lambda p: seen.append(p.done), **no_sleep)
    assert seen[-1] == 30


def test_catch_up_resumes_skipping_cached_messages(db):
    repo.save_messages(db, [parse_message(fake_message(i)) for i in ids(5)])
    client = FakeGmailClient.with_ids(ids(8))
    result = scanner.catch_up(client, db, days=30, **no_sleep)
    assert (result.listed, result.already_cached, result.fetched) == (8, 5, 3)
    assert sorted(sum(client.batches, [])) == ["5", "6", "7"]
    assert "newer_than:30d" in client.last_query


def test_retry_after_is_honored_as_minimum_wait(db):
    waits = []
    client = FakeGmailClient.with_ids(ids(50), fail_counts={"0": 1}, retry_after=30)
    scanner.fetch_metadata(client, db, ids(50), sleep=waits.append, clock=lambda: 0.0)
    assert waits[0] == 30


def test_full_scan_with_nothing_left_switches_later_scans_to_incremental(db):
    client = FakeGmailClient.with_ids(ids(3))
    first = scanner.catch_up(client, db, days=30, **no_sleep)
    assert not first.incremental and "after:" not in client.last_query

    second = scanner.catch_up(client, db, days=30, **no_sleep)
    assert second.incremental
    newest_s = repo.newest_message_date(db) // 1000
    assert f"after:{newest_s - config.INCREMENTAL_OVERLAP_SECONDS}" in client.last_query
    assert "newer_than:30d" in client.last_query


def test_scan_that_gives_up_on_messages_lists_fully_next_time(db):
    scanner.catch_up(FakeGmailClient.with_ids(ids(3), fail_counts={"1": 999}), db, days=30, **no_sleep)
    client = FakeGmailClient.with_ids(ids(3))
    assert not scanner.catch_up(client, db, days=30, **no_sleep).incremental
    assert sum(client.batches, []) == ["1"]  # the given-up message is fetched again


def test_changed_window_or_parse_version_forces_full_listing(db, monkeypatch):
    client = FakeGmailClient.with_ids(ids(3))
    scanner.catch_up(client, db, days=30, **no_sleep)
    assert not scanner.catch_up(client, db, days=60, **no_sleep).incremental
    monkeypatch.setattr(config, "PARSE_VERSION", config.PARSE_VERSION + 1)
    assert not scanner.catch_up(client, db, days=60, **no_sleep).incremental


def sent(msg_id, to, cc="", hours_ago=1):
    extra = [("Cc", cc)] if cc else []
    return fake_message(msg_id, from_header="Me <me@example.com>", to=to,
                        hours_ago=hours_ago, extra_headers=extra)


def test_sent_scan_records_recipients_only_once_per_message(db):
    client = FakeGmailClient({
        "s1": sent("s1", "Help <Help@Shop.com>", cc="friend@example.org"),
        "s2": sent("s2", "help@shop.com"),
    })
    scanner.scan_sent(client, db, **no_sleep)
    scanner.scan_sent(FakeGmailClient(client.messages), db, **no_sleep)  # nothing new to count
    counts = dict(db.execute("SELECT address, count FROM sent_recipients"))
    assert counts == {"help@shop.com": 2, "friend@example.org": 1}
    assert client.headers_requested == [config.SENT_HEADERS]
    assert client.last_query == config.SENT_QUERY  # first run: all time


def test_sent_scan_is_incremental_after_first_complete_run(db):
    client = FakeGmailClient({"s1": sent("s1", "a@shop.com")})
    scanner.scan_sent(client, db, **no_sleep)
    scanner.scan_sent(client, db, **no_sleep)
    assert "after:" in client.last_query


def test_interrupted_incremental_scan_does_not_skip_older_mail_next_time(db):
    # Backfill complete, then weeks of new mail; the run stops after the newest batch.
    old = {str(i): fake_message(str(i), hours_ago=24 * 60) for i in range(3)}
    scanner.catch_up(FakeGmailClient(old), db, days=365, **no_sleep)
    new = {f"n{i}": fake_message(f"n{i}", hours_ago=24 * 21 - i * 10) for i in range(60)}
    newest_first = dict(sorted(new.items(), key=lambda kv: -int(kv[1]["internalDate"])))
    with pytest.raises(GmailAccessError):
        scanner.catch_up(FakeGmailClient({**newest_first, **old}, fatal_on="n59"), db, days=365, **no_sleep)

    client = FakeGmailClient({**newest_first, **old})
    result = scanner.catch_up(client, db, days=365, **no_sleep)
    assert not result.incremental  # full listing, so the unfetched older mail is found
    assert repo.current_message_ids(db) >= set(new)


def test_future_dated_message_does_not_freeze_incremental_listing(db):
    now = 2_000_000_000
    future = fake_message("f")
    future["internalDate"] = str((now + 10 * 86400) * 1000)
    scanner.catch_up(FakeGmailClient({"f": future}), db, days=30, now=now, **no_sleep)
    client = FakeGmailClient({"f": future})
    scanner.catch_up(client, db, days=30, now=now, **no_sleep)
    assert f"after:{now - config.INCREMENTAL_OVERLAP_SECONDS}" in client.last_query


def test_full_listing_repeats_after_full_listing_days(db):
    t0 = 2_000_000_000
    client = FakeGmailClient.with_ids(ids(2))
    scanner.catch_up(client, db, days=30, now=t0, **no_sleep)
    assert scanner.catch_up(client, db, days=30, now=t0 + 86400, **no_sleep).incremental
    # An incremental run must not reset the clock for the next full listing.
    later = t0 + config.FULL_LISTING_DAYS * 86400
    assert not scanner.catch_up(client, db, days=30, now=later, **no_sleep).incremental


def labels_of(db):
    return {i: set(filter(None, l.split(","))) for i, l in db.execute("SELECT id, labels FROM messages")}


def test_each_scan_refreshes_read_state(db):
    msgs = {i: fake_message(i, labels=("INBOX", "UNREAD")) for i in ids(3)}
    scanner.catch_up(FakeGmailClient(msgs), db, days=30, **no_sleep)
    assert all("UNREAD" in l for l in labels_of(db).values())

    client = FakeGmailClient(msgs, read_ids={"0", "1"})  # user read two of them since
    scanner.catch_up(client, db, days=30, **no_sleep)
    labels = labels_of(db)
    assert "UNREAD" not in labels["0"] and "UNREAD" not in labels["1"] and "UNREAD" in labels["2"]
    assert "INBOX" in labels["0"]  # other labels untouched
    assert client.queries[-1].endswith(" is:read") and "newer_than:30d" in client.queries[-1]


def test_full_listing_drops_cached_mail_no_longer_in_gmail(db):
    msgs = {i: fake_message(i) for i in ids(3)}
    scanner.catch_up(FakeGmailClient(msgs), db, days=30, **no_sleep)
    del msgs["1"]  # trashed in Gmail since
    old = fake_message("old", hours_ago=24 * 400)  # outside the window: never dropped
    repo.save_messages(db, [parse_message(old)])
    result = scanner.catch_up(FakeGmailClient(msgs), db, days=60, **no_sleep)  # new window: full listing
    assert result.pruned == 1
    assert repo.current_message_ids(db) == {"0", "2", "old"}


def test_incremental_listing_never_drops_mail(db):
    msgs = {i: fake_message(i) for i in ids(3)}
    scanner.catch_up(FakeGmailClient(msgs), db, days=30, **no_sleep)
    result = scanner.catch_up(FakeGmailClient({"0": msgs["0"]}), db, days=30, **no_sleep)
    assert result.incremental and result.pruned == 0
    assert repo.count_messages(db) == 3
