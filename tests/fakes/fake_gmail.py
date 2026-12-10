"""Fake Gmail at two levels:

- FakeGmailClient replaces bruhblock.gmail.client.GmailClient (for services).
- FakeGoogleService replaces the googleapiclient service object (for testing GmailClient itself).
"""

from __future__ import annotations

from bruhblock.gmail.client import BatchResult, GmailAccessError
from tests.fakes.factories import fake_message


class FakeGmailClient:
    def __init__(
        self,
        messages: dict[str, dict] | None = None,
        fail_counts: dict[str, int] | None = None,
        rate_limit: bool = True,
        fatal_on: str | None = None,
        retry_after: float = 0.0,
        account: str = "me@example.com",
        read_ids: set[str] | None = None,
    ):
        """messages: id -> fake message. fail_counts: id -> times to fail before succeeding.
        rate_limit: whether those failures are rate limits. fatal_on: id whose batch fails fatally."""
        self.messages = messages or {}
        self.fail_counts = dict(fail_counts or {})
        self.rate_limit = rate_limit
        self.fatal_on = fatal_on
        self.retry_after = retry_after
        self.account = account
        self.read_ids = set(read_ids or ())  # what an "is:read" listing returns
        self.queries: list[str] = []
        self.batches: list[list[str]] = []
        self.headers_requested: list[list[str] | None] = []
        self.last_query: str | None = None

    @classmethod
    def with_ids(cls, ids, **kwargs):
        return cls({i: fake_message(i) for i in ids}, **kwargs)

    def list_message_ids(self, query: str) -> list[str]:
        self.queries.append(query)
        if query.endswith(" is:read"):
            return [i for i in self.messages if i in self.read_ids]
        self.last_query = query
        return list(self.messages)

    def account_email(self) -> str:
        return self.account

    def get_metadata(self, ids, headers=None) -> BatchResult:
        self.batches.append(list(ids))
        self.headers_requested.append(headers)
        result = BatchResult()
        for mid in ids:
            if mid == self.fatal_on:
                result.fatal = GmailAccessError("login revoked")
            elif self.fail_counts.get(mid, 0) > 0:
                self.fail_counts[mid] -= 1
                result.failed.append(mid)
                result.rate_limited |= self.rate_limit
                if self.rate_limit:
                    result.retry_after = max(result.retry_after, self.retry_after)
            elif mid in self.messages:
                result.messages.append(self.messages[mid])
            else:
                result.missing.append(mid)
        return result


# ---------------------------------------------------------------- googleapiclient-level fake


class _ListRequest:
    def __init__(self, service):
        self.service = service

    def execute(self, num_retries=0):
        page = self.service.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


class _Batch:
    def __init__(self, callback, service):
        self.callback, self.service, self.ids = callback, service, []

    def add(self, request, request_id):
        self.ids.append(request_id)

    def execute(self):
        if self.service.batch_raises:
            raise self.service.batch_raises
        for mid in self.ids:
            outcome = self.service.outcomes.get(mid)
            if isinstance(outcome, Exception):
                self.callback(mid, None, outcome)
            else:
                self.callback(mid, fake_message(mid), None)


class FakeGoogleService:
    """Mimics service.users().messages().list/get and new_batch_http_request."""

    def __init__(self, pages=None, outcomes=None, batch_raises=None):
        self.pages = list(pages or [])  # successive list() responses; an Exception is raised
        self.outcomes = outcomes or {}  # id -> Exception to deliver to the batch callback
        self.batch_raises = batch_raises
        self.list_calls: list[dict] = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        return _ListRequest(self)

    def get(self, **kwargs):
        return None  # only added to a batch, never executed directly

    def new_batch_http_request(self, callback):
        return _Batch(callback, self)
