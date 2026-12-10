import pytest

from bruhblock.core.keep import KeepList, KeepRule, normalize

ME = "me@example.com"


def keep(*rules):
    return KeepList(KeepRule(level, value) for level, value in rules)


@pytest.mark.parametrize("level, raw, expected", [
    ("domain", " Shop.COM ", "shop.com"),
    ("domain", "@shop.com", "shop.com"),
    ("domain", "news.shop.co.uk", "shop.co.uk"),  # company = registrable domain
    ("domain", "deals@shop.com", "shop.com"),
    ("sender", "Shop <Deals@Shop.com>", "deals@shop.com"),
    ("alias", "Store1@Example.net", "store1@example.net"),
])
def test_normalize(level, raw, expected):
    assert normalize(level, raw) == expected


@pytest.mark.parametrize("level, raw", [
    ("domain", "localhost"), ("sender", "not an address"), ("alias", "@example.net"),
    ("everything", "shop.com"),
])
def test_normalize_rejects_invalid(level, raw):
    with pytest.raises(ValueError):
        normalize(level, raw)


def test_domain_rule_keeps_every_sender_of_that_company():
    k = keep(("domain", "shop.com"))
    assert k.is_kept("deals@shop.com", "shop.com", [ME])
    assert k.is_kept("news@mail.shop.com", "shop.com", [ME])
    assert not k.is_kept("deals@othershop.com", "othershop.com", [ME])


def test_sender_rule_keeps_only_that_address():
    k = keep(("sender", "orders@shop.com"))
    assert k.is_kept("orders@shop.com", "shop.com", [ME])
    assert not k.is_kept("deals@shop.com", "shop.com", [ME])


def test_alias_rule_keeps_mail_from_any_sender_to_that_alias():
    k = keep(("alias", "bank@example.net"))
    assert k.is_kept("alerts@bank.com", "bank.com", [ME, "bank@example.net"])
    assert k.is_kept("deals@shop.com", "shop.com", ["bank@example.net"])
    assert not k.is_kept("deals@shop.com", "shop.com", [ME, "shop@example.net"])


def test_keep_wins_at_any_level_when_rules_overlap():
    # Mail from a sender with no sender rule is still kept by its domain rule, and vice versa.
    k = keep(("domain", "shop.com"), ("sender", "x@other.com"), ("alias", "a@example.net"))
    assert k.match("deals@shop.com", "shop.com", ["b@example.net"]).level == "domain"
    assert k.match("x@other.com", "other.com", ["b@example.net"]).level == "sender"
    assert k.match("y@other.com", "other.com", ["a@example.net"]).level == "alias"
    assert k.match("y@other.com", "other.com", ["b@example.net"]) is None


def test_empty_keep_list_keeps_nothing():
    assert not KeepList().is_kept("deals@shop.com", "shop.com", [ME])
