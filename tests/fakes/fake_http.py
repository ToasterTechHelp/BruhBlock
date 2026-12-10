"""A fake company web server on 127.0.0.1 that records unsubscribe requests."""

from __future__ import annotations

import http.client
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _LoopbackConnection(http.client.HTTPConnection):
    """Plain HTTP over a raw socket (the test guard blocks socket.create_connection)."""

    def connect(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(("127.0.0.1", self.port))
        self.sock = sock


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # e.g. the client gave up (timeout test) before the answer was written


class FakeUnsubscribeServer:
    """status: HTTP status to answer with. delay: seconds to wait before answering."""

    def __init__(self, status: int = 200, delay: float = 0.0, headers: dict | None = None,
                 drip: float = 0.0):
        """drip: send the status line one byte at a time, this many seconds apart, forever."""
        self.status, self.delay, self.headers, self.drip = status, delay, headers or {}, drip
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                outer.requests.append({
                    "method": "POST", "path": self.path, "headers": dict(self.headers),
                    "body": self.rfile.read(length),
                })
                time.sleep(outer.delay)
                while outer.drip:
                    self.wfile.write(b"H")
                    self.wfile.flush()
                    time.sleep(outer.drip)
                self.send_response(outer.status)
                for name, value in outer.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            do_GET = do_POST

            def log_message(self, *args):
                pass

        self.server = _QuietServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def open_connection(self, host, ip, port, timeout):
        """Stands in for the pinned HTTPS connection: plain HTTP to this server."""
        self.opened = (host, ip, port)
        return _LoopbackConnection("127.0.0.1", self.port, timeout=timeout)
