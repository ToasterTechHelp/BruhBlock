"""Thin wrapper over the Gmail API. The only place that issues Gmail requests.

Callers only ever see GmailAccessError for access problems (expired or revoked
login, missing permission); every request goes through the same error rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from googleapiclient.errors import HttpError

from bruhblock import config

RATE_LIMIT_REASONS = (b"ratelimitexceeded", b"userratelimitexceeded")


class GmailAccessError(Exception):
    """Gmail refused access (expired/revoked login, missing permission). Retrying won't help."""


@dataclass
class BatchResult:
    messages: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # temporary: retry later
    missing: list[str] = field(default_factory=list)  # deleted since listing, or unfetchable
    rate_limited: bool = False  # Gmail asked us to slow down
    fatal: GmailAccessError | None = None  # stop: retrying can't succeed


def classify_error(exc: Exception) -> str:
    """'missing', 'rate_limited', 'retry' or 'fatal'."""
    if not isinstance(exc, HttpError):
        return "retry"  # network problems
    status = exc.resp.status
    if status in (400, 404):
        return "missing"
    if status == 429:
        return "rate_limited"
    if status == 403:
        content = (exc.content or b"").lower()
        return "rate_limited" if any(r in content for r in RATE_LIMIT_REASONS) else "fatal"
    if status == 401:
        return "fatal"
    return "retry"  # 5xx and anything else unexpected


class GmailClient:
    def __init__(self, service):
        self._service = service

    def list_message_ids(self, query: str) -> list[str]:
        ids: list[str] = []
        page_token = None
        while True:
            request = self._service.users().messages().list(
                userId="me", q=query, maxResults=500, pageToken=page_token
            )
            try:
                resp = request.execute(num_retries=5)  # retries 429/5xx with backoff
            except HttpError as exc:
                if classify_error(exc) == "fatal":
                    raise GmailAccessError(str(exc)) from exc
                raise
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return ids

    def get_metadata(self, ids: list[str]) -> BatchResult:
        """Fetch header metadata for up to ~50 messages in one batch request."""
        result = BatchResult()

        def on_response(request_id, response, exception):
            if exception is None:
                result.messages.append(response)
                return
            kind = classify_error(exception)
            if kind == "missing":
                result.missing.append(request_id)
            elif kind == "fatal":
                result.fatal = GmailAccessError(str(exception))
            else:
                result.failed.append(request_id)
                result.rate_limited |= kind == "rate_limited"

        batch = self._service.new_batch_http_request(callback=on_response)
        for mid in ids:
            batch.add(
                self._service.users()
                .messages()
                .get(userId="me", id=mid, format="metadata", metadataHeaders=config.METADATA_HEADERS),
                request_id=mid,
            )
        try:
            batch.execute()
        except Exception as exc:  # the whole batch request failed
            kind = classify_error(exc)
            if kind == "fatal":
                return BatchResult(fatal=GmailAccessError(str(exc)))
            return BatchResult(failed=list(ids), rate_limited=kind == "rate_limited")
        return result
