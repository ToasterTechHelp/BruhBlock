import time

import pytest

from bruhblock.core.queries import sender_query
from bruhblock.db import repo
from bruhblock.services import action_jobs, keep, review, unsubscriber
from tests.fakes.fake_gmail import FakeGmailClient
from tests.services.phase2_helpers import SyncRunner, key, mail, setup, tick


@pytest.fixture
def posts(monkeypatch):
    """Replaces the HTTP request: records URLs, answers 200 (or what `posts.status` says)."""
    sent = []

    def fake_post(request):
        sent.append(request.url)
        status = fake_post.status.get(request.url, 200)
        ok = status < 400
        return unsubscriber.Outcome(request.item_id, ok, status, f"HTTP {status}")

    fake_post.status = {}
    fake_post.sent = sent
    monkeypatch.setattr(unsubscriber, "post_one_click", fake_post)
    return fake_post


@pytest.fixture
def gmail(monkeypatch):
    client = FakeGmailClient(search={})
    monkeypatch.setattr(action_jobs, "connected_client", lambda conn: client)
    return client


def test_unsubscribe_sends_only_checked_subscriptions(db, posts, gmail):
    setup(db, mail(1), mail(2, "spoof@shop.com", verdict="fail"), mail(3, "news@shop.com"))
    ids = tick(db, key(), key("spoof@shop.com"), key("news@shop.com"))
    keep.add_rule(db, "sender", "news@shop.com")  # kept after ticking: its tick is cleared
    ids = [s.id for s in repo.subscription_rows(db, marked=True)]

    runner = SyncRunner()
    job_id = action_jobs.start_unsubscribe(runner, db, ids)
    assert posts.sent == ["https://u.shop.com/unsub?t=1"]
    states = {s.key.sender: (s.unsub_state, s.marked) for s in repo.subscription_rows(db, acted_on=True)}
    assert states == {"deals@shop.com": ("sent", False), "spoof@shop.com": ("skipped", False)}
    assert "DMARC" in repo.unsubscribe_states(db)[key("spoof@shop.com")].unsub_detail
    job = repo.get_job(db, job_id)
    assert job.state == "done" and job.detail == "1 unsubscribed, 1 skipped."
    assert gmail.modify_calls == []  # no trash asked for


def test_keep_rule_added_after_ticking_blocks_the_send(db, posts, gmail):
    setup(db, mail(1))
    ids = tick(db, key())
    # Simulate a keep rule that didn't clear the tick (e.g. added in another tab mid-run).
    repo.add_keep_rule(db, "domain", "shop.com")
    action_jobs.start_unsubscribe(SyncRunner(), db, ids)
    assert posts.sent == []
    assert repo.unsubscribe_states(db)[key()].unsub_state == "skipped"


def test_failed_request_is_recorded_and_can_be_retried(db, posts, gmail):
    setup(db, mail(1))
    ids = tick(db, key())
    posts.status["https://u.shop.com/unsub?t=1"] = 404
    runner = SyncRunner()
    action_jobs.start_unsubscribe(runner, db, ids)
    assert repo.unsubscribe_states(db)[key()].unsub_state == "failed"
    assert key() not in review.load(db).handled  # still on the review page

    posts.status.clear()
    action_jobs.start_retry(runner, db, ids)
    assert repo.unsubscribe_states(db)[key()].unsub_state == "sent"
    with pytest.raises(action_jobs.Refused):
        action_jobs.start_retry(runner, db, ids)  # sent: nothing to retry


def test_unsubscribe_needs_the_ticks_it_was_confirmed_with(db, posts, gmail):
    setup(db, mail(1), mail(2, "b@shop.com"))
    ids = tick(db, key())
    other = repo.subscription_rows(db)
    with pytest.raises(action_jobs.Refused):
        action_jobs.start_unsubscribe(SyncRunner(), db, [])
    review.mark(db, "shop.com", key(), False)
    with pytest.raises(action_jobs.Refused):
        action_jobs.start_unsubscribe(SyncRunner(), db, ids)
    assert posts.sent == [] and other


def test_handled_subscriptions_leave_review_and_cannot_be_ticked_again(db, posts, gmail):
    setup(db, mail(1), mail(2, list_id="<b.shop.com>"), mail(3, "x@shop.com", one_click=False))
    ids = tick(db, key(), key(list_id="<b.shop.com>"))
    action_jobs.start_unsubscribe(SyncRunner(), db, ids)
    data = review.load(db)
    assert "shop.com" in data.done
    assert "shop.com" not in {c.domain for c in review.table(data, "review", "", "count", True)}
    assert not review.mark(db, "shop.com", key(), True)
    assert review.mark_all(db, "shop.com", True) == 0


def test_cap_covers_older_lists(db, posts, gmail):
    lists = [f"<l{i}.shop.com>" for i in range(7)]
    setup(db, *(mail(i, list_id=l, hours_ago=10 - i) for i, l in enumerate(lists)))
    ids = tick(db, *(key(list_id=l) for l in lists))
    action_jobs.start_unsubscribe(SyncRunner(), db, ids)
    assert len(posts.sent) == 5
    states = {s.key.list_id: s.unsub_state for s in repo.subscription_rows(db, acted_on=True)}
    assert [states[l] for l in lists] == ["covered"] * 2 + ["sent"] * 5
    assert "shop.com" in review.load(db).done


def preview(db, gmail, ids):
    q = sender_query("deals@shop.com")
    gmail.messages.update({"1": mail(1), "9": mail(9, hours_ago=24 * 400)})
    gmail.search[q] = ["1", "9"]
    return action_jobs.start_find_mail(SyncRunner(), db, ids)


def test_unsubscribe_and_trash_after_preview(db, posts, gmail):
    setup(db, mail(1))
    ids = tick(db, key())
    find_job = preview(db, gmail, ids)
    groups = action_jobs.preview(db, find_job)
    assert [(g.sender, g.count) for g in groups] == [("deals@shop.com", 2)]

    job_id = action_jobs.start_unsubscribe(SyncRunner(), db, ids, find_job)
    assert posts.sent == ["https://u.shop.com/unsub?t=1"]
    assert sorted(gmail.modify_calls[0][0]) == ["1", "9"]
    assert repo.get_job(db, job_id).detail == "1 unsubscribed, 2 emails trashed."

    undo = action_jobs.start_undo(SyncRunner(), db, job_id)
    assert repo.get_job(db, undo).detail == "Restored 2 emails."
    ids_restored, add, remove = gmail.modify_calls[-1]
    assert (sorted(ids_restored), add, remove) == (["1", "9"], ("INBOX",), ("TRASH",))
    with pytest.raises(action_jobs.Refused):
        action_jobs.start_undo(SyncRunner(), db, job_id)  # nothing left in Trash from it


def test_trash_preview_must_match_but_never_expires(db, posts, gmail):
    setup(db, mail(1), mail(2, "b@shop.com"))
    ids = tick(db, key())
    find_job = preview(db, gmail, ids)
    more = tick(db, key("b@shop.com"))
    with pytest.raises(action_jobs.Refused, match="changed"):
        action_jobs.check_preview(db, find_job, ids + more)
    db.execute("UPDATE jobs SET finished_at = ? WHERE id = ?", (int(time.time()) - 30 * 86400, find_job))
    db.commit()
    action_jobs.check_preview(db, find_job, ids)  # a month-old preview is still accepted
    unfinished = repo.create_job(db, action_jobs.FIND, {"subs": ids})
    with pytest.raises(action_jobs.Refused, match="isn't finished"):
        action_jobs.check_preview(db, unfinished, ids)
    assert posts.sent == []


def test_find_mail_reuses_the_preview_for_the_same_subscriptions(db, posts, gmail):
    setup(db, mail(1), mail(2, "b@shop.com"))
    ids = tick(db, key())
    first = preview(db, gmail, ids)
    assert action_jobs.start_find_mail(SyncRunner(), db, list(reversed(ids))) == first
    assert action_jobs.start_find_mail(SyncRunner(), db, ids, fresh=True) != first
    more = tick(db, key("b@shop.com"))
    assert action_jobs.start_find_mail(SyncRunner(), db, ids + more) != first


def test_resume_does_not_repeat_finished_items(db, posts, gmail):
    setup(db, mail(1), mail(2, "b@shop.com"))
    ids = tick(db, key(), key("b@shop.com"))
    # A run that stopped after the first request was sent.
    job_id = repo.create_job(db, action_jobs.UNSUBSCRIBE, {"subs": ids, "trash_from": None})
    repo.add_items(db, job_id, "unsubscribe", [(str(ids[0]), "done", "HTTP 200"), (str(ids[1]), "pending", "")])
    repo.update_job(db, job_id, state="interrupted")

    action_jobs.resume(SyncRunner(), db, job_id)
    assert posts.sent == ["https://u.shop.com/unsub?t=2"]
    assert repo.get_job(db, job_id).state == "done"
    with pytest.raises(action_jobs.Refused):
        action_jobs.resume(SyncRunner(), db, job_id)  # not interrupted any more


def test_run_that_failed_before_trashing_can_be_resumed(db, posts, gmail, monkeypatch):
    setup(db, mail(1))
    ids = tick(db, key())
    find_job = preview(db, gmail, ids)

    def signed_out(conn):
        raise RuntimeError("Sign in again")

    monkeypatch.setattr(action_jobs, "connected_client", signed_out)
    job_id = action_jobs.start_unsubscribe(SyncRunner(), db, ids, find_job)
    job = repo.get_job(db, job_id)
    assert job.state == "failed" and gmail.modify_calls == []
    assert action_jobs.resumable(db, job)

    monkeypatch.setattr(action_jobs, "connected_client", lambda conn: gmail)
    action_jobs.resume(SyncRunner(), db, job_id)
    assert posts.sent == ["https://u.shop.com/unsub?t=1"]  # not sent twice
    assert sorted(gmail.modify_calls[0][0]) == ["1", "9"]
    job = repo.get_job(db, job_id)
    assert job.state == "done" and not action_jobs.resumable(db, job)
