import socket
import threading
import time
from collections import Counter

import pytest

from bruhblock import config
from bruhblock.services import unsubscriber as u
from tests.fakes.fake_http import FakeUnsubscribeServer

PUBLIC_IP = "93.184.216.34"


def public(host, port):
    return [PUBLIC_IP]


def post(server, url="https://u.shop.com/unsub?t=abc&x=1"):
    return u.post_one_click(u.Request(7, url), resolve=public, open_connection=server.open_connection)


def test_post_is_an_rfc8058_one_click_request():
    with FakeUnsubscribeServer() as server:
        outcome = post(server)
    assert outcome == u.Outcome(7, True, 200, "Sent (HTTP 200).")
    [r] = server.requests
    assert r["method"] == "POST" and r["path"] == "/unsub?t=abc&x=1"
    assert r["body"] == b"List-Unsubscribe=One-Click"
    headers = {k.lower(): v for k, v in r["headers"].items()}
    assert headers["content-type"] == "application/x-www-form-urlencoded"
    assert headers["user-agent"] == config.USER_AGENT
    assert "cookie" not in headers and "authorization" not in headers
    assert server.opened == ("u.shop.com", PUBLIC_IP, 443)  # connects to the checked address


def test_redirect_is_not_followed_and_stays_retryable():
    with FakeUnsubscribeServer(status=302, headers={"Location": "https://elsewhere.example/"}) as server:
        outcome = post(server)
    assert not outcome.sent and outcome.status == 302 and "not followed" in outcome.detail
    assert len(server.requests) == 1


@pytest.mark.parametrize("status", [400, 404, 410, 500])
def test_error_status_is_a_failure(status):
    with FakeUnsubscribeServer(status=status) as server:
        outcome = post(server)
    assert not outcome.sent and outcome.status == status


def test_timeout_is_a_failure(monkeypatch):
    monkeypatch.setattr(config, "UNSUB_TIMEOUT_SECONDS", 0.2)
    with FakeUnsubscribeServer(delay=1.0) as server:
        started = time.monotonic()
        outcome = post(server)
    assert not outcome.sent and outcome.status is None and "within" in outcome.detail
    assert time.monotonic() - started < 1.0


def test_a_dripping_answer_is_cut_off_at_the_total_deadline(monkeypatch):
    monkeypatch.setattr(config, "UNSUB_TIMEOUT_SECONDS", 0.5)
    with FakeUnsubscribeServer(drip=0.1) as server:  # one byte every 0.1s, forever
        started = time.monotonic()
        outcome = post(server)
    assert not outcome.sent and "within" in outcome.detail
    assert time.monotonic() - started < 2.0


def test_next_address_is_tried_when_one_does_not_connect():
    with FakeUnsubscribeServer() as server:
        tried = []

        def open_connection(host, ip, port, timeout):
            tried.append(ip)
            conn = server.open_connection(host, ip, port, timeout)
            if ip == "2001:db8::1":
                conn.port = 1  # nothing listens there
            return conn

        outcome = u.post_one_click(u.Request(1, "https://u.shop.com/x"),
                                   resolve=lambda h, p: ["2001:db8::1", PUBLIC_IP],
                                   open_connection=open_connection)
    assert outcome.sent and tried == ["2001:db8::1", PUBLIC_IP]


def test_unsafe_links_are_refused_before_connecting():
    def never(*args):
        raise AssertionError("must not connect")

    for url in ("http://u.shop.com/x", "https://a:b@u.shop.com/x", "javascript:alert(1)"):
        outcome = u.post_one_click(u.Request(1, url), resolve=public, open_connection=never)
        assert not outcome.sent and outcome.detail.startswith("Refused")


def fake_lookup(*addresses):
    def lookup(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    return lookup


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "0.0.0.0",
    "::1", "fe80::1", "fc00::1", "100.64.0.1", "224.0.0.1",
])
def test_private_and_local_addresses_are_refused(address):
    with pytest.raises(u.UnsafeLink):
        u.resolve_public("u.shop.com", 443, lookup=fake_lookup(address))


def test_any_private_address_among_public_ones_is_refused():
    with pytest.raises(u.UnsafeLink):
        u.resolve_public("u.shop.com", 443, lookup=fake_lookup(PUBLIC_IP, "127.0.0.1"))
    assert u.resolve_public("u.shop.com", 443, lookup=fake_lookup(PUBLIC_IP)) == [PUBLIC_IP]


def test_slow_dns_lookup_is_bounded(monkeypatch):
    monkeypatch.setattr(config, "UNSUB_TIMEOUT_SECONDS", 0.2)

    def slow(*args, **kwargs):
        time.sleep(1)
        return []

    with pytest.raises(u.UnsafeLink, match="look up"):
        u.resolve_public("u.shop.com", 443, lookup=slow)


def test_resolving_uses_the_guarded_socket_lookup():
    # conftest blocks DNS; the default lookup must be read at call time, not import time.
    with pytest.raises(RuntimeError, match="must not use the network"):
        u.resolve_public("u.shop.com", 443)


def test_send_all_runs_one_request_at_a_time_per_host():
    active: Counter = Counter()
    peak_per_host: Counter = Counter()
    peak_total = 0
    lock = threading.Lock()

    def slow_post(r):
        nonlocal peak_total
        host = u.host_of(r.url)
        with lock:
            active[host] += 1
            peak_per_host[host] = max(peak_per_host[host], active[host])
            peak_total = max(peak_total, sum(active.values()))
        time.sleep(0.05)
        with lock:
            active[host] -= 1
        return u.Outcome(r.item_id, True, 200, "ok")

    requests = [u.Request(i, f"https://h{i % 4}.example/u?{i}") for i in range(16)]
    results = []
    u.send_all(requests, results.append, post=slow_post, max_parallel=8)
    assert sorted(o.item_id for o in results) == list(range(16))
    assert max(peak_per_host.values()) == 1
    assert peak_total > 1  # different hosts do run in parallel


def test_send_all_caps_parallel_hosts():
    active = peak = 0
    lock = threading.Lock()

    def slow_post(r):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.03)
        with lock:
            active -= 1
        return u.Outcome(r.item_id, True, 200, "ok")

    u.send_all([u.Request(i, f"https://h{i}.example/u") for i in range(12)], lambda o: None,
               post=slow_post, max_parallel=3)
    assert peak <= 3


def test_send_all_records_a_crashing_request_as_failed():
    def crash(r):
        raise RuntimeError("boom")

    results = []
    u.send_all([u.Request(1, "https://h.example/u")], results.append, post=crash)
    assert results == [u.Outcome(1, False, None, "Error: boom")]
