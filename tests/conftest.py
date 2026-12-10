"""Shared test setup. Guarantees tests never touch real data, Gmail or the network."""

import socket

import pytest

from bruhblock import config
from bruhblock.db import connection
from bruhblock.gmail import auth


@pytest.fixture(autouse=True)
def isolate_from_real_data(tmp_path, monkeypatch):
    # Every file the app uses points into a temp dir.
    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "DB_FILE", data / "bruhblock.db")
    monkeypatch.setattr(config, "TOKEN_FILE", data / "token.json")
    monkeypatch.setattr(config, "CREDENTIALS_FILE", data / "credentials.json")
    monkeypatch.setattr(config, "KEEP_FILE", data / "keep.json")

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
