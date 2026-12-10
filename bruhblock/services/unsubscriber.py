"""One-click unsubscribe requests (RFC 8058). The only code that contacts companies.

RFC 8058 "one-click": the sender's email names an https link, and a POST with the
body `List-Unsubscribe=One-Click` to it unsubscribes, with no page to fill in.

Safety:
- https only; no user name/password in the link; redirects are never followed and
  count as failed (retryable), since they may lead to a "please confirm" page.
- At most UNSUB_TIMEOUT_SECONDS per request in total; the DNS lookup is bounded too.
- The link's host must resolve to public internet addresses only. A forged or
  malicious email could otherwise point the request at this computer or the home
  network (router, printer). The connection goes to the checked address itself,
  so a second DNS lookup can't swap it.
- Nothing personal is sent: fixed body, generic user agent, no cookies. The token
  in the link already identifies the subscription.
- About UNSUB_MAX_PARALLEL requests at once across different hosts, but one at a
  time per host: many brands share one email platform's host.
"""

from __future__ import annotations

import http.client
import ipaddress
import queue
import socket
import ssl
import threading
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from bruhblock import config
from bruhblock.core.unsubscribe import safe_url_parts

BODY = b"List-Unsubscribe=One-Click"
MAX_BODY_READ = 64 * 1024


class UnsafeLink(Exception):
    """The link isn't https, or points at a private or local network address."""


@dataclass(frozen=True)
class Request:
    item_id: int  # job item to record the result on
    url: str


@dataclass(frozen=True)
class Outcome:
    item_id: int
    sent: bool
    status: int | None  # HTTP status, None if no response
    detail: str


def _within(seconds: float, fn: Callable):
    """fn(), or TimeoutError after `seconds`. The call is left running in a daemon
    thread if it overruns: getaddrinfo has no timeout of its own."""
    box: queue.Queue = queue.Queue()

    def run():
        try:
            box.put((True, fn()))
        except BaseException as exc:
            box.put((False, exc))

    threading.Thread(target=run, daemon=True, name="dns").start()
    try:
        ok, value = box.get(timeout=seconds)
    except queue.Empty:
        raise TimeoutError("timed out") from None
    if not ok:
        raise value
    return value


def resolve_public(host: str, port: int, lookup: Callable | None = None) -> list[str]:
    """The addresses to try, in order. Refused if any address the host resolves to
    isn't a public internet address (loopback, private, link-local, reserved...)."""
    lookup = lookup or socket.getaddrinfo  # looked up at call time (tests replace it)
    try:
        infos = _within(config.UNSUB_TIMEOUT_SECONDS, lambda: lookup(host, port, type=socket.SOCK_STREAM))
    except OSError as exc:  # includes TimeoutError
        raise UnsafeLink(f"Couldn't look up {host}: {exc}") from exc
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise UnsafeLink(f"{host} has no address")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeLink(f"{host} points to a private or local network address; not sent")
    return addresses


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to a fixed IP, with the certificate checked for the link's host name."""

    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _open_https(host: str, ip: str, port: int, timeout: float) -> http.client.HTTPConnection:
    return _PinnedHTTPSConnection(host, ip, port, timeout)


def _cut_off(conn: http.client.HTTPConnection) -> None:
    """The deadline timer: wake a blocked read by shutting the socket down."""
    sock = conn.sock
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def post_one_click(
    request: Request,
    *,
    resolve: Callable[[str, int], list[str]] = resolve_public,
    open_connection: Callable[[str, str, int, float], http.client.HTTPConnection] = _open_https,
) -> Outcome:
    """One request, abandoned if not complete within UNSUB_TIMEOUT_SECONDS of
    connecting, so a server dripping its answer can't hold up its host's queue."""
    timeout = config.UNSUB_TIMEOUT_SECONDS

    def failed(detail: str, status: int | None = None) -> Outcome:
        return Outcome(request.item_id, False, status, detail)

    parts = safe_url_parts(request.url)
    if parts is None:
        return failed("Refused: not a plain https link.")
    host, port, path = parts
    try:
        addresses = resolve(host, port)
    except UnsafeLink as exc:
        return failed(f"Refused: {exc}")

    # All addresses passed the public check: try them in order until one connects
    # (e.g. an IPv6 address listed first on a network without IPv6).
    conn, error = None, None
    for ip in addresses:
        candidate = open_connection(host, ip, port, timeout)
        try:
            candidate.connect()
        except ssl.SSLError as exc:
            candidate.close()
            return failed(f"Secure connection failed: {exc.reason or exc}")
        except OSError as exc:
            candidate.close()
            error = exc
            continue
        conn = candidate
        break
    if conn is None:
        return failed(f"Couldn't connect: {error}")

    deadline = threading.Timer(timeout, _cut_off, args=(conn,))
    deadline.daemon = True
    deadline.start()
    try:
        conn.request("POST", path, body=BODY, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": config.USER_AGENT,
        })
        response = conn.getresponse()
        response.read(MAX_BODY_READ)
        status = response.status
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, TimeoutError) or deadline.finished.is_set():
            return failed(f"No complete answer within {timeout:g}s.")
        return failed(f"Network error: {exc}")
    finally:
        deadline.cancel()
        conn.close()

    if 200 <= status < 300:
        return Outcome(request.item_id, True, status, f"Sent (HTTP {status}).")
    if 300 <= status < 400:
        # A redirect may lead to a "please confirm" page, so the unsubscribe isn't known
        # to have worked: it stays retryable instead of counting as done. Never followed.
        return failed(f"Redirected (HTTP {status}), not followed, so not confirmed. "
                      "Retry later, or unsubscribe from one of their emails by hand.", status)
    return failed(f"Refused by the sender (HTTP {status}).", status)


def host_of(url: str) -> str:
    parts = safe_url_parts(url)
    return parts[0] if parts else ""


def send_all(
    requests: Iterable[Request],
    on_result: Callable[[Outcome], None],
    *,
    post: Callable[[Request], Outcome] | None = None,
    max_parallel: int | None = None,
) -> None:
    """Send every request: up to `max_parallel` hosts at once, one request at a time
    per host. `on_result` is called in this thread as results come in."""
    post = post or post_one_click  # looked up at call time, so tests can replace it
    by_host: dict[str, list[Request]] = defaultdict(list)
    for r in requests:
        by_host[host_of(r.url)].append(r)
    if not by_host:
        return
    results: queue.Queue = queue.Queue()
    finished = object()

    def work(host_requests: list[Request]) -> None:
        try:
            for r in host_requests:
                try:
                    results.put(post(r))
                except Exception as exc:  # never lose an item: record it as failed
                    results.put(Outcome(r.item_id, False, None, f"Error: {exc}"))
        finally:
            results.put(finished)

    workers = min(max_parallel or config.UNSUB_MAX_PARALLEL, len(by_host))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="unsubscribe") as pool:
        # Busiest host first: its requests run one at a time, so it sets the finish time.
        for host_requests in sorted(by_host.values(), key=len, reverse=True):
            pool.submit(work, host_requests)
        remaining = len(by_host)
        while remaining:
            item = results.get()
            if item is finished:
                remaining -= 1
            else:
                on_result(item)
