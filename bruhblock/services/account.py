"""Gmail sign-in state for the web page.

Sign-in runs in a background thread because Google's sign-in page completes in
another browser tab. Nothing here signs in on its own: the browser flow starts
only from the Connect Gmail button.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from bruhblock.core.addresses import owner_problem
from bruhblock.db import connection, repo
from bruhblock.gmail import auth
from bruhblock.gmail.client import GmailAccessError, GmailClient
from bruhblock.services.review import ACCOUNT_KEY, account_email

SIGNED_IN = "signed_in"
NEEDS_SIGN_IN = "needs_sign_in"
SIGNING_IN = "signing_in"
CHECKING = "checking"
PROBLEM = "problem"  # e.g. missing credentials.json


@dataclass
class AccountState:
    status: str = CHECKING
    message: str = ""

    @property
    def busy(self) -> bool:
        return self.status in (CHECKING, SIGNING_IN)


class Account:
    def __init__(self):
        self._lock = threading.Lock()
        self.state = AccountState()

    def _set(self, status: str, message: str = "") -> None:
        with self._lock:
            self.state = AccountState(status, message)

    def check(self) -> None:
        """Check the saved login without opening a browser (may refresh the token)."""
        try:
            auth.get_credentials(interactive=False)
            self._set(SIGNED_IN)
        except auth.SignInNeeded:
            self._set(NEEDS_SIGN_IN)
        except auth.AuthError as exc:
            self._set(PROBLEM, str(exc))
        except Exception as exc:  # offline, Google unreachable
            self._set(PROBLEM, f"Couldn't check the Gmail login: {exc}")

    def check_in_background(self) -> None:
        """Also the "Check again" button, e.g. after starting offline."""
        self._set(CHECKING)
        threading.Thread(target=self.check, daemon=True, name="account-check").start()

    def needs_sign_in(self, message: str = "") -> None:
        """A job found the login expired or revoked."""
        self._set(NEEDS_SIGN_IN, message)

    def start_sign_in(self) -> bool:
        """Connect Gmail / Sign in again. "Sign in again" (already signed in) always opens
        Google's sign-in; otherwise a still-valid saved login is reused."""
        with self._lock:
            if self.state.status == SIGNING_IN:
                return False
            force = self.state.status == SIGNED_IN
            self.state = AccountState(SIGNING_IN, "Finish signing in in the browser tab that opened.")
        threading.Thread(target=self._sign_in, args=(force,), daemon=True, name="sign-in").start()
        return True

    def _sign_in(self, force: bool) -> None:
        try:
            # Not saved yet: a login for the wrong account must not replace a good one.
            creds = auth.get_credentials(interactive=True, force=force, save=False)
            email = GmailClient(auth.service_for(creds)).account_email().lower()
            conn = connection.connect(run_migrations=False)
            try:
                problem = adopt_account(conn, email)
            finally:
                conn.close()
            if problem:
                self.check()  # the saved login is untouched: show its real state
                self._set(self.state.status, problem)
                return
            auth.save_login(creds)
            self._set(SIGNED_IN)
        except auth.AuthError as exc:
            self._set(PROBLEM, str(exc))
        except GmailAccessError as exc:
            self._set(NEEDS_SIGN_IN, f"Gmail refused access: {exc}")
        except Exception as exc:  # closed the tab, timed out, offline
            self._set(NEEDS_SIGN_IN, f"Sign-in didn't finish: {exc}")


def adopt_account(conn, email: str) -> str | None:
    """Accept `email` as the account whose mail is cached, or say why not.

    The cache, keep rules and choices belong to one account: never mix two.
    """
    stored = account_email(conn)
    problem = owner_problem(email, stored, [] if stored else repo.recipient_lists(conn))
    if problem:
        return problem + " Sign in with the right Google account."
    repo.set_meta(conn, ACCOUNT_KEY, email)
    return None


class WrongAccount(Exception):
    """The saved login is for a different Gmail account than the cached data."""


def connected_client(conn) -> GmailClient:
    """A Gmail client for background jobs: never opens a browser (raises SignInNeeded),
    and refuses a login for a different account than the cached data."""
    client = GmailClient(auth.build_service())
    problem = adopt_account(conn, client.account_email().lower())
    if problem:
        raise WrongAccount(problem)
    return client


def describe_job_error(exc: Exception) -> tuple[bool, str]:
    """(needs sign-in, message to show) for a failed job."""
    if isinstance(exc, WrongAccount):
        return True, str(exc)
    if isinstance(exc, (auth.SignInNeeded, GmailAccessError)):
        return True, "Gmail login expired, was revoked, or lacks a permission. Click Connect Gmail, then try again."
    return False, f"{type(exc).__name__}: {exc}"
