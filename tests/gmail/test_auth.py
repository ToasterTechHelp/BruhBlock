import json

import pytest

from bruhblock import config
from bruhblock.gmail import auth
from bruhblock.gmail.auth import load_saved_login
from tests.conftest import REAL_GET_CREDENTIALS

READ = "https://www.googleapis.com/auth/gmail.readonly"
MODIFY = "https://www.googleapis.com/auth/gmail.modify"


def write_token(path, scopes):
    path.write_text(json.dumps({
        "token": "x", "refresh_token": "y", "client_id": "id", "client_secret": "secret",
        "scopes": scopes,
    }))
    return path


def test_read_only_login_is_not_used_when_write_scope_is_needed(tmp_path):
    # Phase 2 asks for modify: a read-only login must trigger a new sign-in.
    token = write_token(tmp_path / "token.json", [READ])
    assert load_saved_login(token, [READ, MODIFY]) is None


def test_login_with_granted_scopes_is_used(tmp_path):
    token = write_token(tmp_path / "token.json", [READ, MODIFY])
    assert load_saved_login(token, [READ]) is not None
    assert load_saved_login(token, [READ, MODIFY]) is not None


def test_space_separated_scopes_are_understood(tmp_path):
    token = write_token(tmp_path / "token.json", f"{READ} {MODIFY}")
    assert load_saved_login(token, [MODIFY]) is not None


def test_missing_or_corrupt_token_gives_no_login(tmp_path):
    assert load_saved_login(tmp_path / "nope.json", [READ]) is None
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert load_saved_login(bad, [READ]) is None


def test_non_interactive_never_starts_browser_sign_in(monkeypatch):
    def explode(*a, **k):
        raise AssertionError("browser sign-in started")

    monkeypatch.setattr(auth.InstalledAppFlow, "from_client_secrets_file", explode)
    config.CREDENTIALS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CREDENTIALS_FILE.write_text("{}")
    with pytest.raises(auth.SignInNeeded):
        REAL_GET_CREDENTIALS(interactive=False)  # no saved login
    write_token(config.TOKEN_FILE, [READ])
    with pytest.raises(auth.SignInNeeded):
        REAL_GET_CREDENTIALS([READ, MODIFY], interactive=False)  # missing permission
