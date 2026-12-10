from bruhblock.core.parsing import parse_message
from bruhblock.core.queries import sender_query
from bruhblock.db import repo
from bruhblock.services import keep, scanner, trasher
from tests.fakes.fake_gmail import FakeGmailClient
from tests.services.phase2_helpers import ALIAS, ME, mail, setup

PAIRS = frozenset({("deals@shop.com", ALIAS)})
Q = sender_query("deals@shop.com")


def world(db):
    """Cached and uncached mail; the Gmail search returns all of it."""
    cached = {
        "c1": mail("c1"),
        "c2": mail("c2", to=f"{ME}, b@example.net"),  # same sender, other alias
        "c3": mail("c3", to=f"{ME}, {ALIAS}, k@example.net"),  # also sent to a kept alias
        "c4": mail("c4", labels=("INBOX", "STARRED")),  # search shouldn't return it; code checks anyway
        "c5": mail("c5", "deals@shop.com.evil.com"),  # Gmail's from: matches loosely
    }
    old = {"old1": mail("old1", hours_ago=24 * 500), "old2": mail("old2", labels=("IMPORTANT",), hours_ago=24 * 600)}
    setup(db, *cached.values())
    keep.add_rule(db, "alias", "k@example.net")
    client = FakeGmailClient({**cached, **old}, search={Q: [*cached, *old]})
    return client


def test_find_mail_checks_every_result_in_code(db):
    client = world(db)
    result = trasher.find_mail(client, db, PAIRS, sleep=lambda s: None)
    assert sorted(f.id for f in result.candidates) == ["c1", "old1"]
    assert result.excluded["kept"] == 1
    assert result.excluded["sent to a different address of yours"] == 1
    assert result.excluded["starred, Important or already in Trash"] == 2
    assert result.excluded["different sender"] == 1
    # Only uncached mail was fetched, and it wasn't added to the cache.
    assert sorted(i for batch in client.batches for i in batch) == ["old1", "old2"]
    assert repo.cached_records(db, ["old1"]) == {}


def items_for(db, client, job_id=None):
    result = trasher.find_mail(client, db, PAIRS, sleep=lambda s: None)
    job_id = job_id or repo.create_job(db, "unsubscribe")
    repo.add_items(db, job_id, "trash", [(f.id, "pending", trasher.to_detail(f)) for f in result.candidates])
    return job_id, repo.job_items(db, job_id, "trash", ["pending"])


def test_trash_only_what_is_in_both_preview_and_fresh_search(db):
    client = world(db)
    client.messages["c6"] = mail("c6")
    client.search[Q].append("c6")
    repo.save_messages(db, [parse_message(client.messages["c6"])])
    job_id, items = items_for(db, client)
    assert {i.ref for i in items} == {"c1", "old1", "c6"}

    # Since the preview: c6 was starred (so the search no longer returns it), and
    # new mail c7 arrived (never previewed, so never trashed).
    client.search[Q] = [i for i in client.search[Q] if i != "c6"] + ["c7"]
    result = trasher.trash(client, db, PAIRS, items)
    assert (result.trashed, result.skipped) == (2, 1)
    assert [sorted(ids) for ids, add, _ in client.modify_calls] == [["c1", "old1"]]
    assert client.modify_calls[0][1] == ("TRASH",)
    states = {i.ref: i.state for i in repo.job_items(db, job_id, "trash")}
    assert states == {"c1": "done", "old1": "done", "c6": "skipped"}
    # Trashed mail drops out of the review counts.
    assert "c1" not in {m.id for m in repo.review_messages(db)}


def test_trash_rechecks_keep_rules_added_after_the_preview(db):
    client = world(db)
    job_id, items = items_for(db, client)
    keep.add_rule(db, "sender", "deals@shop.com")
    result = trasher.trash(client, db, PAIRS, items)
    assert result.trashed == 0 and client.modify_calls == []


def test_trash_reports_messages_gmail_no_longer_has(db):
    client = world(db)
    job_id, items = items_for(db, client)
    del client.messages["old1"]
    result = trasher.trash(client, db, PAIRS, items)
    assert (result.trashed, result.missing) == (1, 1)
    assert {i.ref: i.state for i in repo.job_items(db, job_id, "trash")}["old1"] == "failed"


def test_restore_takes_back_exactly_the_logged_messages(db):
    client = world(db)
    job_id, items = items_for(db, client)
    trasher.trash(client, db, PAIRS, items)
    client.messages["c2"]["labelIds"].append("TRASH")  # trashed by you, not by this run
    repo.set_meta(db, scanner.INBOX_BACKFILL_KEY, '{"at": 1}')

    restore_job = repo.create_job(db, "restore")
    repo.add_items(db, restore_job, "restore",
                   [(i.ref, "pending", i.detail) for i in repo.job_items(db, job_id, "trash", ["done"])])
    restored, gone = trasher.restore(client, db, job_id, repo.job_items(db, restore_job, "restore"))
    assert (restored, gone) == (2, 0)
    assert sorted(i for ids, _, remove in client.modify_calls[1:] for i in ids) == ["c1", "old1"]
    assert all(remove == ("TRASH",) for _, _, remove in client.modify_calls[1:])
    assert "TRASH" in client.messages["c2"]["labelIds"]
    assert "INBOX" in client.messages["c1"]["labelIds"] and "TRASH" not in client.messages["c1"]["labelIds"]
    assert {i.state for i in repo.job_items(db, job_id, "trash")} == {"restored"}
    assert "c1" in {m.id for m in repo.review_messages(db)}
    assert repo.get_meta(db, scanner.INBOX_BACKFILL_KEY) == ""  # next scan lists fully


def undo(db, client, job_id):
    restore_job = repo.create_job(db, "restore")
    repo.add_items(db, restore_job, "restore",
                   [(i.ref, "pending", i.detail) for i in repo.job_items(db, job_id, "trash", ["done"])])
    return trasher.restore(client, db, job_id, repo.job_items(db, restore_job, "restore"))


def test_resumed_trash_keeps_mail_trashed_just_before_a_stop_undoable(db):
    client = world(db)
    job_id, items = items_for(db, client)
    # An earlier try trashed c1 in Gmail, then the server stopped before logging it.
    client.messages["c1"]["labelIds"].append("TRASH")
    client.search[Q].remove("c1")  # Gmail's search leaves out Trash
    result = trasher.trash(client, db, PAIRS, items)
    assert (result.trashed, result.skipped) == (2, 0)
    assert {i.ref: i.state for i in repo.job_items(db, job_id, "trash")} == {"c1": "done", "old1": "done"}
    assert undo(db, client, job_id) == (2, 0)
    assert "TRASH" not in client.messages["c1"]["labelIds"]


def test_undo_returns_mail_to_the_inbox_only_if_it_was_there_when_trashed(db):
    client = world(db)
    job_id, items = items_for(db, client)
    client.messages["c1"]["labelIds"].remove("INBOX")  # archived after the scan
    trasher.trash(client, db, PAIRS, items)
    undo(db, client, job_id)
    assert "INBOX" not in client.messages["c1"]["labelIds"]
    assert "INBOX" in client.messages["old1"]["labelIds"]


def test_undo_settles_mail_gmail_no_longer_has(db):
    client = world(db)
    job_id, items = items_for(db, client)
    trasher.trash(client, db, PAIRS, items)
    del client.messages["old1"]  # Trash emptied
    assert undo(db, client, job_id) == (1, 1)
    assert {i.ref: i.state for i in repo.job_items(db, job_id, "trash")} == {"c1": "restored", "old1": "failed"}
    assert not repo.job_items(db, job_id, "trash", ["done"])  # so Undo isn't offered again


def test_mail_taken_out_of_trash_in_gmail_is_found_again(db):
    client = world(db)
    repo.set_trashed(db, ["c1"], True)  # cache says Trash, but Gmail's search returns it
    result = trasher.find_mail(client, db, PAIRS, sleep=lambda s: None)
    assert "c1" in {f.id for f in result.candidates}
    assert "c1" in {m.id for m in repo.review_messages(db)}
