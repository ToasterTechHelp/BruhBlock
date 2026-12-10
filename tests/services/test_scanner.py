import pytest

from bruhblock import config
from bruhblock.core.parsing import parse_message
from bruhblock.db import repo
from bruhblock.gmail.client import GmailAccessError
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
    assert waits[0] == config.PACE_START * config.PACE_SLOWDOWN


def test_pacing_does_not_slow_for_non_rate_limit_failures(db):
    waits = []
    client = FakeGmailClient.with_ids(ids(50), fail_counts={"0": 1}, rate_limit=False)
    scanner.fetch_metadata(client, db, ids(50), sleep=waits.append, clock=lambda: 0.0)
    assert waits[0] == config.PACE_START * config.PACE_SPEEDUP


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
