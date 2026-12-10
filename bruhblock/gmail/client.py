"""Thin wrapper over the Gmail API. The only place that issues Gmail requests."""

from __future__ import annotations

from dataclasses import dataclass, field

from googleapiclient.errors import HttpError

from bruhblock import config


@dataclass
class BatchResult:
    messages: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # retryable (rate limits, server errors)
    missing: list[str] = field(default_factory=list)  # 404: deleted since listing


class GmailClient:
    def __init__(self, service):
        self._service = service

    def list_message_ids(self, query: str) -> list[str]:
        ids: list[str] = []
        page_token = None
        while True:
            resp = (
                self._service.users()
                .messages()
                .list(userId="me", q=query, maxResults=500, pageToken=page_token)
                .execute(num_retries=5)  # retries 429/5xx with backoff
            )
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return ids

    def get_metadata(self, ids: list[str], headers: list[str] | None = None) -> BatchResult:
        """Fetch header metadata for up to ~50 messages in one batch request."""
        headers = headers or config.METADATA_HEADERS
        result = BatchResult()

        def on_response(request_id, response, exception):
            if exception is None:
                result.messages.append(response)
            elif isinstance(exception, HttpError) and exception.resp.status == 404:
                result.missing.append(request_id)
            else:
                result.failed.append(request_id)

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
        except Exception:  # network hiccup: the whole batch is retryable
            return BatchResult(failed=list(ids))
        return result
