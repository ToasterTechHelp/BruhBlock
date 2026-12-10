"""OAuth sign-in and token storage."""

from __future__ import annotations

import json
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from bruhblock import config


class AuthError(Exception):
    pass


def token_covers(token_path: Path, scopes: list[str]) -> bool:
    """True if the saved login was granted every requested scope.

    Read the scopes stored in the file itself: passing `scopes` to
    Credentials.from_authorized_user_file overwrites them, which would make a
    read-only token look like it has write access.
    """
    try:
        saved = json.loads(token_path.read_text()).get("scopes") or []
    except (OSError, ValueError):
        return False
    if isinstance(saved, str):
        saved = saved.split()
    return set(scopes) <= set(saved)


def get_credentials(scopes: list[str] | None = None) -> Credentials:
    """Load the saved login, refresh it, or run the browser sign-in."""
    scopes = scopes or config.SCOPES
    if not config.CREDENTIALS_FILE.exists():
        raise AuthError(
            f"Missing {config.CREDENTIALS_FILE}. In Google Cloud Console create an OAuth "
            "client ID of type 'Desktop app' and save its JSON there."
        )

    creds = None
    if config.TOKEN_FILE.exists() and token_covers(config.TOKEN_FILE, scopes):
        creds = Credentials.from_authorized_user_file(str(config.TOKEN_FILE))

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            # Apps in Google "Testing" mode get refresh tokens that expire after 7 days.
            creds = None

    # Missing, expired or lacking a newly needed scope: sign in again for all of them.
    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(config.CREDENTIALS_FILE), scopes)
        creds = flow.run_local_server(port=0)

    config.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN_FILE.write_text(creds.to_json())
    return creds


def build_service(scopes: list[str] | None = None):
    return build("gmail", "v1", credentials=get_credentials(scopes), cache_discovery=False)
