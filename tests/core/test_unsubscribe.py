import pytest

from bruhblock.core import unsubscribe as u
from bruhblock.core.grouping import SubscriptionKey
from bruhblock.core.keep import KeepList, KeepRule
from bruhblock.core.parsing import MessageRecord

ME = "me@gmail.com"
DOMAINS = ("example.net",)
AUTH = "mx.google.com; dmarc=pass (p=NONE) header.from=shop.com"
URL = "https://u.shop.com/unsub?t=abc"


@pytest.mark.parametrize("header, expected", [
    (f"<mailto:u@shop.com?subject=unsub>, <{URL}>", URL),
    (f"<{URL}>, <https://other.example/u>", URL),
    ("<https://u.shop.com/a?\r\n  t=1>", "https://u.shop.com/a?t=1"),  # folded header
    ("<http://u.shop.com/unsub>", ""),  # not https
    ("<https://user:pw@u.shop.com/unsub>", ""),  # credentials in the link
    ("<mailto:u@shop.com>", ""),
    ("https://u.shop.com/no-brackets", ""),
    ("", ""),
])
def test_one_click_url(header, expected):
    assert u.one_click_url(header) == expected


def test_safe_url_parts():
    assert u.safe_url_parts("https://U.Shop.com:8443/a/b?x=1&y=2") == ("u.shop.com", 8443, "/a/b?x=1&y=2")
    assert u.safe_url_parts("https://u.shop.com") == ("u.shop.com", 443, "/")
    assert u.safe_url_parts("https://u.shop.com:99999/") is None
    assert u.safe_url_parts("ftp://u.shop.com/") is None


def rec(i, sender="deals@shop.com", alias="a@example.net", *, date=100, one_click=True,
        auth=AUTH, url=URL, list_id=""):
    return MessageRecord(
        id=str(i), thread_id=None, internal_date=date, from_name="Shop", from_addr=sender,
        from_domain=sender.rpartition("@")[2].split(".", sender.count(".") - 1)[-1],
        recipients=tuple(sorted({ME, alias} - {""})), list_unsub=f"<{url}>" if url else "",
        one_click=one_click, labels=("INBOX",), subject=f"s{i}", list_id=list_id,
        auth_results=auth, raw_headers="[]", parse_version=3,
    )


def key(sender="deals@shop.com", alias="a@example.net", list_id=""):
    return SubscriptionKey(sender, alias, list_id)


def plan(ticked, messages, keep=(), cap=5):
    return u.plan(ticked, messages, KeepList(KeepRule(l, v) for l, v in keep), ME, DOMAINS, cap)


def test_sends_using_the_newest_email():
    [p] = plan([u.Ticked(1, key())], [rec(1, date=100, url="https://u.shop.com/old"), rec(2, date=200)])
    assert (p.state, p.url, p.message_id) == (u.SEND, URL, "2")


@pytest.mark.parametrize("keep", [
    [("domain", "shop.com")], [("sender", "deals@shop.com")], [("alias", "a@example.net")],
])
def test_kept_subscriptions_are_skipped(keep):
    [p] = plan([u.Ticked(1, key())], [rec(1)], keep=keep)
    assert p.state == u.SKIPPED and "Keep" in p.reason and p.url == ""


def test_newest_email_kept_via_another_alias_is_skipped():
    # Sent to two of your aliases; keyed on the first, but the other one is kept.
    m = rec(1)
    m = MessageRecord(**{**m.__dict__, "recipients": ("a@example.net", "b@example.net", ME)})
    [p] = plan([u.Ticked(1, key())], [m], keep=[("alias", "b@example.net")])
    assert p.state == u.SKIPPED


@pytest.mark.parametrize("message, reason", [
    (rec(1, one_click=False), "one-click"),
    (rec(1, url=""), "one-click"),
    (rec(1, url="http://u.shop.com/x"), "one-click"),
    (rec(1, auth=""), "DMARC"),
    (rec(1, auth=AUTH.replace("pass", "fail")), "DMARC"),
])
def test_skipped_without_one_click_or_dmarc(message, reason):
    [p] = plan([u.Ticked(1, key())], [message])
    assert p.state == u.SKIPPED and reason in p.reason


def test_newest_email_decides_even_if_an_older_one_passed():
    [p] = plan([u.Ticked(1, key())], [rec(1, date=100), rec(2, date=200, auth="")])
    assert p.state == u.SKIPPED and p.message_id == "2"


def test_no_cached_email_or_own_address_is_skipped():
    [p] = plan([u.Ticked(1, key())], [])
    assert p.state == u.SKIPPED
    own = "x@example.net"
    [p] = plan([u.Ticked(1, key(own))], [rec(1, own, auth=AUTH.replace("shop.com", "example.net"))])
    assert p.state == u.SKIPPED and "own" in p.reason


def test_cap_sends_only_the_newest_lists_per_sender_and_alias():
    ticked = [u.Ticked(i, key(list_id=f"l{i}")) for i in range(8)]
    messages = [rec(i, date=1000 + i, list_id=f"l{i}") for i in range(8)]
    # another alias of the same sender has its own cap
    ticked.append(u.Ticked(99, key(alias="b@example.net")))
    messages.append(rec(99, alias="b@example.net"))
    result = {p.sub_id: p for p in plan(ticked, messages)}
    assert {i for i, p in result.items() if p.state == u.SEND} == {3, 4, 5, 6, 7, 99}
    assert {i for i, p in result.items() if p.state == u.COVERED} == {0, 1, 2}


def test_cap_counts_only_sendable_subscriptions():
    ticked = [u.Ticked(i, key(list_id=f"l{i}")) for i in range(6)]
    messages = [rec(i, date=1000 + i, list_id=f"l{i}", auth="" if i == 5 else AUTH) for i in range(6)]
    result = {p.sub_id: p.state for p in plan(ticked, messages)}
    assert result == {0: u.SEND, 1: u.SEND, 2: u.SEND, 3: u.SEND, 4: u.SEND, 5: u.SKIPPED}
