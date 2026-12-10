"""Localhost-only protections (safety rule 7).

The server binds to 127.0.0.1, so other machines can't reach it. These checks
stop *web pages* open in your browser from using it:
- Host must be localhost/127.0.0.1. Blocks "DNS rebinding", where a malicious
  site points its own domain name at 127.0.0.1 to talk to local servers.
- Any request that changes something (POST etc.) needs a secret token that
  only pages served by this app know (CSRF protection), and if the browser
  says where the request came from (Origin), it must be this app.
"""

from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse

LOCAL_HOSTNAMES = {"127.0.0.1", "localhost"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "x-csrf-token"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _hostname(value: str) -> str:
    return (urlsplit(f"//{value}").hostname or "").lower()


def check(method: str, host: str, origin: str | None, csrf: str | None, token: str) -> str | None:
    """Why the request is refused, or None if it's allowed."""
    if _hostname(host) not in LOCAL_HOSTNAMES:
        return "Host is not localhost"
    if method.upper() in SAFE_METHODS:
        return None
    if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
        return "Request came from another site"  # includes another local port, and "null"
    if not csrf or not secrets.compare_digest(csrf, token):
        return "Missing or wrong CSRF token (reload the page)"
    return None


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next):
        reason = check(
            request.method,
            request.headers.get("host", ""),
            request.headers.get("origin"),
            request.headers.get(CSRF_HEADER),
            self.token,
        )
        if reason:
            return PlainTextResponse(f"Refused: {reason}", status_code=403)
        return await call_next(request)
