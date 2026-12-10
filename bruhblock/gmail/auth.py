"""OAuth sign-in and token storage."""

from __future__ import annotations

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from bruhblock import config


class AuthError(Exception):
    pass


def get_credentials(scopes: list[str] | None = None) -> Credentials:
    """Load the saved login, refresh it, or run the browser sign-in."""
    scopes = scopes or config.SCOPES
    if not config.CREDENTIALS_FILE.exists():
        raise AuthError(
            f"Missing {config.CREDENTIALS_FILE}. In Google Cloud Console create an OAuth "
            "client ID of type 'Desktop app' and save its JSON there."
        )

    creds = None
    if config.TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(config.TOKEN_FILE), scopes)

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            # Apps in Google "Testing" mode get refresh tokens that expire after 7 days.
            creds = None

    if not creds or not creds.valid or not creds.has_scopes(scopes):
        flow = InstalledAppFlow.from_client_secrets_file(str(config.CREDENTIALS_FILE), scopes)
        creds = flow.run_local_server(port=0)

    config.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.TOKEN_FILE.write_text(creds.to_json())
    return creds


def build_service(scopes: list[str] | None = None):
    return build("gmail", "v1", credentials=get_credentials(scopes), cache_discovery=False)
