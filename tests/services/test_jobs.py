from bruhblock.db import repo
from bruhblock.gmail import auth
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import account, scan_jobs


def test_job_success_and_failure_are_recorded(db):
    def ok(conn, job_id):
        repo.update_job(conn, job_id, done=5, total=5)
        return "all good"

    def boom(conn, job_id):
        raise auth.SignInNeeded("expired")

    errors = []
    runner = JobRunner({"ok": ok, "boom": boom},
                       on_error=lambda kind, exc: errors.append(kind) or "sign in again")
    runner.run_now(repo.create_job(db, "ok"), "ok")
    runner.run_now(repo.create_job(db, "boom"), "boom")
    jobs = repo.latest_jobs(db)
    assert (jobs["ok"].state, jobs["ok"].detail, jobs["ok"].done) == ("done", "all good", 5)
    assert (jobs["boom"].state, jobs["boom"].error) == ("failed", "sign in again")
    assert errors == ["boom"]


def test_unfinished_jobs_are_marked_interrupted_on_restart(db):
    running = repo.create_job(db, "inbox_scan")
    repo.update_job(db, running, state="running", done=10, total=100)
    assert repo.mark_unfinished_jobs_interrupted(db) == 1
    job = repo.latest_jobs(db)["inbox_scan"]
    assert job.state == "interrupted" and job.done == 10


def test_scan_jobs_never_open_a_browser(db, monkeypatch):
    seen = {}

    def fake_build_service(scopes=None, *, interactive=False):
        seen["interactive"] = interactive
        raise auth.SignInNeeded("no login")

    monkeypatch.setattr(auth, "build_service", fake_build_service)
    runner = JobRunner(scan_jobs.JOBS, on_error=lambda k, e: str(account.describe_job_error(e)[0]))
    runner.run_now(repo.create_job(db, scan_jobs.INBOX), scan_jobs.INBOX)
    assert seen == {"interactive": False}
    assert repo.latest_jobs(db)[scan_jobs.INBOX].error == "True"


def test_scan_refuses_an_account_the_cache_does_not_belong_to(db, monkeypatch):
    from bruhblock.core.parsing import parse_message
    from tests.fakes.factories import fake_message
    from tests.fakes.fake_gmail import FakeGmailClient

    repo.save_messages(db, [parse_message(fake_message(i, to="me@example.com")) for i in range(3)])
    monkeypatch.setattr(auth, "build_service", lambda *a, **k: object())
    monkeypatch.setattr(account, "GmailClient", lambda service: FakeGmailClient(account="other@example.com"))
    runner = JobRunner(scan_jobs.JOBS, on_error=lambda k, e: type(e).__name__)
    runner.run_now(repo.create_job(db, scan_jobs.INBOX), scan_jobs.INBOX)
    assert repo.latest_jobs(db)[scan_jobs.INBOX].error == "WrongAccount"
    assert repo.get_meta(db, "account_email") is None

    monkeypatch.setattr(account, "GmailClient", lambda service: FakeGmailClient(account="me@example.com"))
    runner.run_now(repo.create_job(db, scan_jobs.INBOX), scan_jobs.INBOX)
    assert repo.latest_jobs(db)[scan_jobs.INBOX].state == "done"
    assert repo.get_meta(db, "account_email") == "me@example.com"


def test_action_jobs_do_not_wait_behind_a_running_scan(db):
    import threading

    from bruhblock.services import action_jobs
    from bruhblock.web.app import create_app

    app = create_app(check_account=False)
    assert set(app.state.scans._jobs) == set(scan_jobs.JOBS)
    assert set(app.state.actions._jobs) == set(action_jobs.JOBS)

    release, finished = threading.Event(), threading.Event()
    scans = JobRunner({"scan": lambda conn, job_id: release.wait(5) and "scanned"})
    actions = JobRunner({"find": lambda conn, job_id: finished.set() or "found"})
    scans.start("scan")
    try:
        actions.start("find")
        assert finished.wait(5), "the action job waited for the scan"
        assert scans.active()
    finally:
        release.set()
