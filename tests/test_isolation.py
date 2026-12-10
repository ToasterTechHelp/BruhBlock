"""The safety net itself: tests must never reach real data, Gmail or the network."""

import socket
from pathlib import Path

import pytest

from bruhblock import config
from bruhblock.gmail import auth


def test_every_config_path_except_code_root_points_to_temp_dir(tmp_path):
    # Scans all Path settings, so a data file added later can't slip through.
    paths = {n: v for n, v in vars(config).items() if isinstance(v, Path) and n != "ROOT"}
    assert {"DATA_DIR", "DB_FILE", "TOKEN_FILE", "CREDENTIALS_FILE", "KEEP_FILE"} <= paths.keys()
    for name, path in paths.items():
        assert tmp_path in path.parents, f"config.{name} still points at real data: {path}"


def test_gmail_sign_in_is_blocked():
    with pytest.raises(RuntimeError):
        auth.build_service()


@pytest.mark.parametrize(
    "attempt",
    [
        lambda: socket.create_connection(("example.com", 443)),
        lambda: socket.getaddrinfo("example.com", 443),
        lambda: socket.socket().connect(("93.184.215.14", 443)),
        lambda: socket.socket().connect_ex(("93.184.215.14", 443)),
        lambda: socket.socket().connect(("localhost", 443)),  # needs DNS: blocked too
    ],
    ids=["create_connection", "dns", "connect", "connect_ex", "connect_by_name"],
)
def test_network_is_blocked(attempt):
    with pytest.raises(RuntimeError):
        attempt()
