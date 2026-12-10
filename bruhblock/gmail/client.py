"""Thin wrapper over the Gmail API. The only place that issues Gmail requests.

Callers only ever see GmailAccessError for access problems (expired or revoked
login, missing permission); every request goes through the same error rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from google.auth.exceptions import RefreshError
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
    retry_after: float = 0.0  # seconds Gmail asked us to wait (Retry-After), 0 if none
    fatal: GmailAccessError | None = None  # stop: retrying can't succeed


def classify_error(exc: Exception) -> str:
    """'missing', 'rate_limited', 'retry' or 'fatal'."""
    if isinstance(exc, RefreshError):
        return "fatal"  # login expired (7-day Testing-mode limit) or revoked mid-scan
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


def retry_after_seconds(exc: Exception) -> float:
    """The Retry-After delay Gmail sent with an error, in seconds (capped), or 0."""
    resp = getattr(exc, "resp", None)
    getter = getattr(resp, "get", None)
    value = getter("retry-after") if callable(getter) else None
    try:
        seconds = float(value)
    except (TypeError, ValueError):  # missing, or an HTTP date (not used by Gmail)
        return 0.0
    return min(max(seconds, 0.0), config.RETRY_AFTER_MAX)


class GmailClient:
    def __init__(self, service):
        self._service = service

    @staticmethod
    def _execute(request) -> dict:
        """Run one request (retrying 429/5xx with backoff); fatal errors become GmailAccessError."""
        try:
            return request.execute(num_retries=5)
        except Exception as exc:
            if classify_error(exc) == "fatal":
                raise GmailAccessError(str(exc)) from exc
            raise

    def list_message_ids(self, query: str) -> list[str]:
        ids: list[str] = []
        page_token = None
        while True:
            request = self._service.users().messages().list(
                userId="me", q=query, maxResults=500, pageToken=page_token
            )
            resp = self._execute(request)
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return ids

    def account_email(self) -> str:
        """The signed-in Gmail address."""
        return self._execute(self._service.users().getProfile(userId="me"))["emailAddress"]

    def get_metadata(self, ids: list[str], headers: list[str] | None = None) -> BatchResult:
        """Fetch header metadata for up to ~50 messages in one batch request."""
        result = BatchResult()
        headers = headers or config.METADATA_HEADERS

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
                if kind == "rate_limited":
                    result.rate_limited = True
                    result.retry_after = max(result.retry_after, retry_after_seconds(exception))

        batch = self._service.new_batch_http_request(callback=on_response)
        for mid in ids:
            batch.add(
                self._service.users()
                .messages()
                .get(userId="me", id=mid, format="metadata", metadataHeaders=headers),
                request_id=mid,
            )
        try:
            batch.execute()
        except Exception as exc:  # the whole batch request failed
            kind = classify_error(exc)
            if kind == "fatal":
                return BatchResult(fatal=GmailAccessError(str(exc)))
            limited = kind == "rate_limited"
            return BatchResult(
                failed=list(ids),
                rate_limited=limited,
                retry_after=retry_after_seconds(exc) if limited else 0.0,
            )
        return result

    def modify_labels(self, ids: list[str], *, add: tuple[str, ...] = (), remove: tuple[str, ...] = ()) -> list[str]:
        """Add/remove labels on messages (TRASH moves to or out of Trash; it never deletes).
        Returns the IDs Gmail no longer has (e.g. emptied from Trash); the rest succeeded.

        One batchModify call for all of `ids` (keep it to at most 1000). If Gmail rejects
        the call because of a bad or missing ID, each message is done on its own; then
        only "not found" counts as missing, and any other error is raised.
        """
        body = {"addLabelIds": list(add), "removeLabelIds": list(remove)}
        messages = self._service.users().messages()
        try:
            self._execute(messages.batchModify(userId="me", body={"ids": list(ids), **body}))
            return []
        except GmailAccessError:
            raise
        except Exception as exc:
            if classify_error(exc) != "missing":
                raise
        missing = []
        for mid in ids:
            try:
                self._execute(messages.modify(userId="me", id=mid, body=body))
            except GmailAccessError:
                raise
            except Exception as exc:
                if not (isinstance(exc, HttpError) and exc.resp.status == 404):
                    raise
                missing.append(mid)
        return missing
