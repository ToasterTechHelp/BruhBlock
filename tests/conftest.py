"""Shared test setup. Guarantees tests never touch real data, Gmail or the network."""

import socket
from pathlib import Path

import pytest

from bruhblock import config
from bruhblock.db import connection
from bruhblock.gmail import auth

REAL_DATA_DIR = config.DATA_DIR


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

    # No outbound network at all.
    def no_network(*args, **kwargs):
        raise RuntimeError("Tests must not use the network.")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)  # DNS lookups


@pytest.fixture
def db():
    conn = connection.connect()
    yield conn
    conn.close()
