import json

from bruhblock.gmail.auth import token_covers

READ = "https://www.googleapis.com/auth/gmail.readonly"
MODIFY = "https://www.googleapis.com/auth/gmail.modify"


def write_token(path, scopes):
    path.write_text(json.dumps({"token": "x", "refresh_token": "y", "scopes": scopes}))
    return path


def test_read_only_token_does_not_cover_new_write_scope(tmp_path):
    # Phase 2 asks for modify: a read-only login must trigger a new sign-in.
    token = write_token(tmp_path / "token.json", [READ])
    assert not token_covers(token, [READ, MODIFY])


def test_token_covers_granted_scopes(tmp_path):
    token = write_token(tmp_path / "token.json", [READ, MODIFY])
    assert token_covers(token, [READ])
    assert token_covers(token, [READ, MODIFY])


def test_space_separated_scopes_are_understood(tmp_path):
    token = write_token(tmp_path / "token.json", f"{READ} {MODIFY}")
    assert token_covers(token, [MODIFY])


def test_missing_or_corrupt_token_covers_nothing(tmp_path):
    assert not token_covers(tmp_path / "nope.json", [READ])
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert not token_covers(bad, [READ])
