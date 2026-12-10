import pytest

from bruhblock import config
from bruhblock.core.parsing import UnsubMethod, parse_message, registrable_domain, unsub_method
from tests.fakes.factories import ONE_CLICK_POST, fake_message

# ---------------------------------------------------------------- one-click detection


def test_one_click_requires_post_header_and_https_url():
    m = fake_message(1, list_unsub="<https://shop.com/u>", unsub_post=ONE_CLICK_POST)
    assert parse_message(m).one_click


def test_no_one_click_without_post_header():
    assert not parse_message(fake_message(1, list_unsub="<https://shop.com/u>")).one_click


def test_no_one_click_with_only_mailto():
    m = fake_message(1, list_unsub="<mailto:u@shop.com>", unsub_post=ONE_CLICK_POST)
    assert not parse_message(m).one_click


def test_no_one_click_over_plain_http():
    m = fake_message(1, list_unsub="<http://shop.com/u>", unsub_post=ONE_CLICK_POST)
    assert not parse_message(m).one_click


@pytest.mark.parametrize(
    "list_unsub, one_click, expected",
    [
        ("<https://x.com/u>", True, UnsubMethod.ONE_CLICK),
        ("<https://x.com/u>, <mailto:u@x.com>", False, UnsubMethod.LINK_AND_MAILTO),
        ("<mailto:u@x.com>", False, UnsubMethod.MAILTO),
        ("<https://x.com/u>", False, UnsubMethod.WEB_LINK),
        ("", False, UnsubMethod.NONE),
    ],
)
def test_unsub_method(list_unsub, one_click, expected):
    assert unsub_method(list_unsub, one_click) == expected


# ---------------------------------------------------------------- fields


def test_sender_lowercased_and_grouped_by_registrable_domain():
    r = parse_message(fake_message(1, '"Deals" <Deals@Email.Shop.CO.UK>'))
    assert r.from_addr == "deals@email.shop.co.uk"
    assert r.from_domain == "shop.co.uk"
    assert r.from_name == "Deals"


@pytest.mark.parametrize(
    "host, expected",
    [("offers.jcpenney.com", "jcpenney.com"), ("m.learn.coursera.org", "coursera.org"), ("", "")],
)
def test_registrable_domain(host, expected):
    assert registrable_domain(host) == expected


def test_recipients_collected_from_all_headers_for_catch_all():
    m = fake_message(
        1, to="Alias <OneZo@MyDomain.com>, other@x.com",
        extra_headers=[("Delivered-To", "me@gmail.com"), ("X-Original-To", "onezo@mydomain.com")],
    )
    assert parse_message(m).recipients == ("me@gmail.com", "onezo@mydomain.com", "other@x.com")


def test_list_id_auth_results_and_version_saved():
    m = fake_message(1, extra_headers=[
        ("List-Id", "<promo.shop.com>"),
        ("Authentication-Results", "mx.google.com; dkim=pass; dmarc=pass"),
    ])
    r = parse_message(m)
    assert r.list_id == "<promo.shop.com>"
    assert "dmarc=pass" in r.auth_results
    assert r.parse_version == config.PARSE_VERSION


def test_only_gmails_topmost_auth_header_is_kept():
    m = fake_message(1, extra_headers=[
        ("Authentication-Results", "mx.google.com; dkim=pass; dmarc=fail"),
        ("Authentication-Results", "evil.example; dmarc=pass"),
    ])
    assert parse_message(m).auth_results == "mx.google.com; dkim=pass; dmarc=fail"


def test_forged_gmail_auth_header_below_a_non_gmail_one_is_ignored():
    # A sender-added header labelled mx.google.com is never at the top; Gmail's own is.
    m = fake_message(1, extra_headers=[
        ("Authentication-Results", "relay.example; dmarc=fail"),
        ("Authentication-Results", "mx.google.com; dmarc=pass"),
    ])
    assert parse_message(m).auth_results == ""


def test_no_auth_header_gives_empty_auth_results():
    assert parse_message(fake_message(1)).auth_results == ""


def test_parse_version_read_at_call_time(monkeypatch):
    monkeypatch.setattr(config, "PARSE_VERSION", 99)
    assert parse_message(fake_message(1)).parse_version == 99


def test_missing_headers_do_not_crash():
    r = parse_message({"id": "1", "payload": {"headers": []}})
    assert r.from_addr == "" and not r.one_click and r.recipients == ()
