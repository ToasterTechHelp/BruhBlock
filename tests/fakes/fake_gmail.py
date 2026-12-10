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
    ):
        """messages: id -> fake message. fail_counts: id -> times to fail before succeeding.
        rate_limit: whether those failures are rate limits. fatal_on: id whose batch fails fatally."""
        self.messages = messages or {}
        self.fail_counts = dict(fail_counts or {})
        self.rate_limit = rate_limit
        self.fatal_on = fatal_on
        self.batches: list[list[str]] = []

    @classmethod
    def with_ids(cls, ids, **kwargs):
        return cls({i: fake_message(i, f"s{i} <s{i}@shop.com>") for i in ids}, **kwargs)

    def list_message_ids(self, query: str) -> list[str]:
        self.last_query = query
        return list(self.messages)

    def get_metadata(self, ids, headers=None) -> BatchResult:
        self.batches.append(list(ids))
        result = BatchResult()
        for mid in ids:
            if mid == self.fatal_on:
                result.fatal = GmailAccessError("login revoked")
            elif self.fail_counts.get(mid, 0) > 0:
                self.fail_counts[mid] -= 1
                result.failed.append(mid)
                result.rate_limited |= self.rate_limit
            elif mid in self.messages:
                result.messages.append(self.messages[mid])
            else:
                result.missing.append(mid)
        return result


# ---------------------------------------------------------------- googleapiclient-level fake


class _Request:
    def __init__(self, kind, kwargs, service):
        self.kind, self.kwargs, self.service = kind, kwargs, service

    def execute(self, num_retries=0):
        return self.service.pages.pop(0)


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
        self.pages = list(pages or [])  # responses returned by successive list() calls
        self.outcomes = outcomes or {}  # id -> Exception to deliver to the batch callback
        self.batch_raises = batch_raises
        self.list_calls: list[dict] = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        return _Request("list", kwargs, self)

    def get(self, **kwargs):
        return _Request("get", kwargs, self)

    def new_batch_http_request(self, callback):
        return _Batch(callback, self)
