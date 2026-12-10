from types import SimpleNamespace

import pytest
from googleapiclient.errors import HttpError

from bruhblock.gmail.client import GmailAccessError, GmailClient, classify_error
from tests.fakes.fake_gmail import FakeGoogleService


def http_error(status, content=b"{}"):
    return HttpError(SimpleNamespace(status=status, reason="x"), content)


RATE_LIMIT_403 = b'{"error": {"errors": [{"reason": "rateLimitExceeded"}]}}'
PERMISSION_403 = b'{"error": {"errors": [{"reason": "insufficientPermissions"}]}}'


@pytest.mark.parametrize(
    "exc, expected",
    [
        (http_error(404), "missing"),
        (http_error(400), "missing"),
        (http_error(429), "rate_limited"),
        (http_error(403, RATE_LIMIT_403), "rate_limited"),
        (http_error(403, PERMISSION_403), "fatal"),
        (http_error(401), "fatal"),
        (http_error(500), "retry"),
        (http_error(503), "retry"),
        (ConnectionError("down"), "retry"),
    ],
)
def test_classify_error(exc, expected):
    assert classify_error(exc) == expected


def test_list_follows_pages():
    service = FakeGoogleService(pages=[
        {"messages": [{"id": "1"}, {"id": "2"}], "nextPageToken": "p2"},
        {"messages": [{"id": "3"}]},
    ])
    assert GmailClient(service).list_message_ids("q") == ["1", "2", "3"]
    assert service.list_calls[1]["pageToken"] == "p2"


def test_list_handles_no_results():
    assert GmailClient(FakeGoogleService(pages=[{}])).list_message_ids("q") == []


def test_list_raises_access_error_when_login_revoked():
    with pytest.raises(GmailAccessError):
        GmailClient(FakeGoogleService(pages=[http_error(401)])).list_message_ids("q")


def test_whole_batch_auth_failure_is_fatal():
    result = GmailClient(FakeGoogleService(batch_raises=http_error(401))).get_metadata(["1"])
    assert isinstance(result.fatal, GmailAccessError) and not result.failed


def test_batch_separates_found_missing_and_retryable():
    service = FakeGoogleService(outcomes={"2": http_error(404), "3": http_error(429), "4": http_error(500)})
    result = GmailClient(service).get_metadata(["1", "2", "3", "4"])
    assert [m["id"] for m in result.messages] == ["1"]
    assert result.missing == ["2"]
    assert result.failed == ["3", "4"]
    assert result.rate_limited and result.fatal is None


def test_server_errors_alone_are_not_rate_limiting():
    result = GmailClient(FakeGoogleService(outcomes={"1": http_error(503)})).get_metadata(["1"])
    assert result.failed == ["1"] and not result.rate_limited


def test_auth_failure_is_fatal():
    result = GmailClient(FakeGoogleService(outcomes={"1": http_error(401)})).get_metadata(["1", "2"])
    assert isinstance(result.fatal, GmailAccessError)


def test_network_error_retries_whole_batch_without_slowing_down():
    service = FakeGoogleService(batch_raises=ConnectionError("down"))
    result = GmailClient(service).get_metadata(["1", "2"])
    assert result.failed == ["1", "2"] and not result.messages and not result.rate_limited


class _Resp(dict):
    """Like httplib2.Response: a dict of lowercase headers with a status."""

    def __init__(self, status, headers):
        super().__init__(headers)
        self.status, self.reason = status, "x"


def test_retry_after_from_rate_limited_message_is_reported_and_capped():
    limited = HttpError(_Resp(429, {"retry-after": "12"}), b"{}")
    huge = HttpError(_Resp(429, {"retry-after": "99999"}), b"{}")
    result = GmailClient(FakeGoogleService(outcomes={"1": limited})).get_metadata(["1"])
    assert result.retry_after == 12
    result = GmailClient(FakeGoogleService(outcomes={"1": huge})).get_metadata(["1"])
    assert result.retry_after == 60  # config.RETRY_AFTER_MAX


def test_missing_or_unreadable_retry_after_is_zero():
    for headers in ({}, {"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}):
        exc = HttpError(_Resp(429, headers), b"{}")
        assert GmailClient(FakeGoogleService(outcomes={"1": exc})).get_metadata(["1"]).retry_after == 0


def test_failed_token_refresh_is_fatal_not_retried():
    from google.auth.exceptions import RefreshError

    assert classify_error(RefreshError("invalid_grant")) == "fatal"
    result = GmailClient(FakeGoogleService(batch_raises=RefreshError("invalid_grant"))).get_metadata(["1"])
    assert isinstance(result.fatal, GmailAccessError) and not result.failed
    with pytest.raises(GmailAccessError):
        GmailClient(FakeGoogleService(pages=[RefreshError("invalid_grant")])).list_message_ids("q")


def test_modify_labels_uses_one_batch_call():
    service = FakeGoogleService()
    assert GmailClient(service).modify_labels(["1", "2"], add=("TRASH",)) == []
    assert service.modify_calls == [
        {"userId": "me", "body": {"ids": ["1", "2"], "addLabelIds": ["TRASH"], "removeLabelIds": []}}
    ]


def test_modify_labels_falls_back_per_message_when_one_is_missing():
    service = FakeGoogleService(modify_errors={"batch": http_error(400), "2": http_error(404)})
    missing = GmailClient(service).modify_labels(["1", "2"], remove=("TRASH",))
    assert missing == ["2"]
    assert [c.get("id") for c in service.modify_calls] == [None, "1", "2"]


def test_modify_labels_raises_on_errors_other_than_not_found():
    # a 400 for one message is a bad request, not "message gone"
    service = FakeGoogleService(modify_errors={"batch": http_error(400), "2": http_error(400)})
    with pytest.raises(HttpError):
        GmailClient(service).modify_labels(["1", "2"], add=("TRASH",))


def test_modify_labels_stops_on_access_errors():
    service = FakeGoogleService(modify_errors={"batch": http_error(403, PERMISSION_403)})
    with pytest.raises(GmailAccessError):
        GmailClient(service).modify_labels(["1"], add=("TRASH",))
