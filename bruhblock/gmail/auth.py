"""OAuth sign-in and token storage."""

from __future__ import annotations

from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from bruhblock import config


class AuthError(Exception):
    pass


class SignInNeeded(AuthError):
    """No usable saved login: the user has to sign in (first time, 7-day expiry, new scope)."""


def load_saved_login(token_path: Path, scopes: list[str]) -> Credentials | None:
    """The saved login if it was granted every requested scope, else None.

    Never pass `scopes` to from_authorized_user_file: it would overwrite the
    scopes saved in the file, making a read-only login look like it has write access.
    """
    try:
        creds = Credentials.from_authorized_user_file(str(token_path))
    except (OSError, ValueError):  # missing or corrupt
        return None
    return creds if creds.has_scopes(scopes) else None


def get_credentials(
    scopes: list[str] | None = None, *, interactive: bool = False, force: bool = False
) -> Credentials:
    """Load the saved login and refresh it if needed.

    With interactive=False (the default) this never opens a browser: it raises
    SignInNeeded instead, so a background job can't pop up a sign-in page.
    With interactive=True it runs the browser sign-in when needed; force=True
    (with interactive) ignores the saved login and always signs in afresh.
    """
    scopes = scopes or config.SCOPES
    if not config.CREDENTIALS_FILE.exists():
        raise AuthError(
            f"Missing {config.CREDENTIALS_FILE}. In Google Cloud Console create an OAuth "
            "client ID of type 'Desktop app' and save its JSON there."
        )

    creds = None if (force and interactive) else load_saved_login(config.TOKEN_FILE, scopes)

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            # Apps in Google "Testing" mode get refresh tokens that expire after 7 days.
            creds = None

    # Missing, expired or lacking a newly needed scope: sign in again for all of them.
    if not creds or not creds.valid:
        if not interactive:
            raise SignInNeeded("Sign in to Gmail to continue.")
        flow = InstalledAppFlow.from_client_secrets_file(str(config.CREDENTIALS_FILE), scopes)
        creds = flow.run_local_server(port=0, timeout_seconds=config.SIGN_IN_TIMEOUT_SECONDS)

    config.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN_FILE.write_text(creds.to_json())
    return creds


def forget_login() -> None:
    """Delete the saved login (e.g. it belongs to a different account than the cached data)."""
    config.TOKEN_FILE.unlink(missing_ok=True)


def build_service(scopes: list[str] | None = None, *, interactive: bool = False, force: bool = False):
    creds = get_credentials(scopes, interactive=interactive, force=force)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)
