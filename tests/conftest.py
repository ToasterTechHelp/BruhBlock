"""Shared test setup. Guarantees tests never touch real data, Gmail or the network."""

import socket
from pathlib import Path

import pytest

from bruhblock import config
from bruhblock.db import connection
from bruhblock.gmail import auth

REAL_DATA_DIR = config.DATA_DIR
LOOPBACK_IPS = {"127.0.0.1", "::1"}
# The real function, for the one test that checks it never starts a browser sign-in.
REAL_GET_CREDENTIALS = auth.get_credentials


def data_paths() -> dict[str, Path]:
    """Every config path inside the real data dir, including ones added later."""
    return {
        name: value
        for name, value in vars(config).items()
        if isinstance(value, Path) and (value == REAL_DATA_DIR or REAL_DATA_DIR in value.parents)
    }


@pytest.fixture(autouse=True)
def isolate_from_real_data(tmp_path, monkeypatch):
    # Every config path under data/ is moved into a temp dir.
    temp_data = tmp_path / "data"
    for name, path in data_paths().items():
        monkeypatch.setattr(config, name, temp_data / path.relative_to(REAL_DATA_DIR))

    # No real Gmail sign-in.
    def no_real_gmail(*args, **kwargs):
        raise RuntimeError("Tests must not connect to Gmail; use tests/fakes.")

    monkeypatch.setattr(auth, "get_credentials", no_real_gmail)
    monkeypatch.setattr(auth, "build_service", no_real_gmail)

    # No outbound network at all. Loopback IPs stay allowed: on Windows, asyncio's
    # event loop (used by the web test client) talks to itself over a 127.0.0.1 socket pair.
    def no_network(*args, **kwargs):
        raise RuntimeError("Tests must not use the network.")

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def loopback_only(real):
        def guarded(sock, address, *args, **kwargs):
            host = address[0] if isinstance(address, tuple) else None
            if host not in LOOPBACK_IPS:
                no_network()
            return real(sock, address, *args, **kwargs)

        return guarded

    monkeypatch.setattr(socket.socket, "connect", loopback_only(real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", loopback_only(real_connect_ex))
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)  # DNS lookups


@pytest.fixture
def db():
    conn = connection.connect()
    yield conn
    conn.close()
