"""Shared setup for the unsubscribe / trash / undo tests."""

from __future__ import annotations

from bruhblock.core.grouping import SubscriptionKey
from bruhblock.core.parsing import parse_message
from bruhblock.db import connection, repo
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import action_jobs, review
from tests.fakes.factories import ONE_CLICK_POST, fake_message

ME = "me@example.com"
ALIAS = "a@example.net"


def auth(domain="shop.com", verdict="pass"):
    return f"mx.google.com; dkim=pass; dmarc={verdict} (p=NONE) header.from={domain}"


def mail(i, sender="deals@shop.com", to=f"{ME}, {ALIAS}", *, labels=("INBOX",), verdict="pass",
         hours_ago=1, list_id="", one_click=True):
    domain = sender.rpartition("@")[2]
    extra = [("Authentication-Results", auth(domain, verdict))]
    if list_id:
        extra.append(("List-Id", list_id))
    return fake_message(i, from_header=f"Shop <{sender}>", to=to, labels=labels, hours_ago=hours_ago,
                        list_unsub=f"<https://u.{domain}/unsub?t={i}>",
                        unsub_post=ONE_CLICK_POST if one_click else "", extra_headers=extra)


def setup(db, *messages):
    repo.set_meta(db, review.ACCOUNT_KEY, ME)
    review.set_own_domains(db, "example.net")
    # mail to other aliases, so ALIAS isn't on most messages (like real mail)
    filler = [mail(f"o{i}", f"x@other{i}.com", to=f"{ME}, o{i}@example.net") for i in range(10)]
    repo.save_messages(db, [parse_message(m) for m in (*messages, *filler)])


def key(sender="deals@shop.com", alias=ALIAS, list_id=""):
    return SubscriptionKey(sender, alias, list_id)


def tick(db, *keys) -> list[int]:
    for k in keys:
        assert review.mark(db, k.sender.rpartition("@")[2], k, True), k
    rows = {s.key: s.id for s in repo.subscription_rows(db, marked=True)}
    return [rows[k] for k in keys]


class SyncRunner:
    """Runs each job immediately in this thread (the real runner uses a worker thread)."""

    def __init__(self):
        self.runner = JobRunner(action_jobs.JOBS, on_error=lambda kind, exc: f"{type(exc).__name__}: {exc}")
        self.started: list[str] = []

    def start(self, kind, params=None, *, resume=None):
        conn = connection.connect(run_migrations=False)
        try:
            job_id = resume if resume is not None else repo.create_job(conn, kind, params)
        finally:
            conn.close()
        self.started.append(kind)
        self.runner.run_now(job_id, kind)
        return job_id

    def active(self) -> bool:
        return False
