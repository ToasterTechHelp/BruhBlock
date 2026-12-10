"""Gmail sign-in state for the web page.

Sign-in runs in a background thread because Google's sign-in page completes in
another browser tab. Nothing here signs in on its own: the browser flow starts
only from the Connect Gmail button.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from bruhblock.db import connection, repo
from bruhblock.gmail import auth
from bruhblock.gmail.client import GmailAccessError, GmailClient
from bruhblock.services.review import ACCOUNT_KEY

SIGNED_IN = "signed_in"
NEEDS_SIGN_IN = "needs_sign_in"
SIGNING_IN = "signing_in"
CHECKING = "checking"
PROBLEM = "problem"  # e.g. missing credentials.json


@dataclass
class AccountState:
    status: str = CHECKING
    message: str = ""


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
        threading.Thread(target=self.check, daemon=True, name="account-check").start()

    def needs_sign_in(self, message: str = "") -> None:
        """A job found the login expired or revoked."""
        self._set(NEEDS_SIGN_IN, message)

    def start_sign_in(self) -> bool:
        with self._lock:
            if self.state.status == SIGNING_IN:
                return False
            self.state = AccountState(SIGNING_IN, "Finish signing in in the browser tab that opened.")
        threading.Thread(target=self._sign_in, daemon=True, name="sign-in").start()
        return True

    def _sign_in(self) -> None:
        try:
            service = auth.build_service(interactive=True, force=True)
            email = GmailClient(service).account_email().lower()
            conn = connection.connect(run_migrations=False)
            try:
                previous = repo.get_meta(conn, ACCOUNT_KEY)
                if previous and previous != email:
                    # The cache, keep rules and choices belong to the other account: don't mix them.
                    auth.forget_login()
                    self._set(NEEDS_SIGN_IN, f"You signed in as {email}, but BruhBlock's data belongs "
                              f"to {previous}. Sign in as {previous}.")
                    return
                repo.set_meta(conn, ACCOUNT_KEY, email)
            finally:
                conn.close()
            self._set(SIGNED_IN)
        except auth.AuthError as exc:
            self._set(PROBLEM, str(exc))
        except GmailAccessError as exc:
            self._set(NEEDS_SIGN_IN, f"Gmail refused access: {exc}")
        except Exception as exc:  # closed the tab, timed out, offline
            self._set(NEEDS_SIGN_IN, f"Sign-in didn't finish: {exc}")
