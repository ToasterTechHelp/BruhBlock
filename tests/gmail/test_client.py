from types import SimpleNamespace

from googleapiclient.errors import HttpError

from bruhblock.gmail.client import GmailClient
from tests.fakes.fake_gmail import FakeGoogleService


def http_error(status):
    return HttpError(SimpleNamespace(status=status, reason="x"), b"{}")


def test_list_follows_pages():
    service = FakeGoogleService(pages=[
        {"messages": [{"id": "1"}, {"id": "2"}], "nextPageToken": "p2"},
        {"messages": [{"id": "3"}]},
    ])
    assert GmailClient(service).list_message_ids("q") == ["1", "2", "3"]
    assert service.list_calls[1]["pageToken"] == "p2"


def test_list_handles_no_results():
    assert GmailClient(FakeGoogleService(pages=[{}])).list_message_ids("q") == []


def test_batch_separates_found_missing_and_retryable():
    service = FakeGoogleService(outcomes={"2": http_error(404), "3": http_error(429)})
    result = GmailClient(service).get_metadata(["1", "2", "3"])
    assert [m["id"] for m in result.messages] == ["1"]
    assert result.missing == ["2"]
    assert result.failed == ["3"]


def test_whole_batch_retryable_on_network_error():
    service = FakeGoogleService(batch_raises=ConnectionError("down"))
    result = GmailClient(service).get_metadata(["1", "2"])
    assert result.failed == ["1", "2"] and not result.messages
