"""The safety net itself: tests must never reach real data, Gmail or the network."""

import socket

import pytest

from bruhblock import config
from bruhblock.gmail import auth


def test_data_paths_point_to_temp_dir(tmp_path):
    for path in (config.DB_FILE, config.TOKEN_FILE, config.CREDENTIALS_FILE, config.KEEP_FILE):
        assert tmp_path in path.parents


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
    ],
    ids=["create_connection", "dns", "connect", "connect_ex"],
)
def test_network_is_blocked(attempt):
    with pytest.raises(RuntimeError):
        attempt()
