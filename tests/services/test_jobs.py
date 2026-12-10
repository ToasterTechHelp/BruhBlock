from bruhblock.db import repo
from bruhblock.gmail import auth
from bruhblock.jobs.runner import JobRunner
from bruhblock.services import scan_jobs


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
    runner = JobRunner(scan_jobs.JOBS, on_error=lambda k, e: str(scan_jobs.needs_sign_in(e)))
    runner.run_now(repo.create_job(db, scan_jobs.INBOX), scan_jobs.INBOX)
    assert seen == {"interactive": False}
    assert repo.latest_jobs(db)[scan_jobs.INBOX].error == "True"
