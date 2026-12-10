import pytest

from bruhblock.core.keep import KeepList, KeepRule
from bruhblock.core.queries import Found, exclusion_reason, sender_query

ME = "me@gmail.com"
DOMAINS = ("example.net",)
PAIRS = frozenset({("deals@shop.com", "a@example.net")})


def test_sender_query_excludes_protected_mail():
    q = sender_query("Deals@Shop.com")
    assert q.startswith('from:"deals@shop.com" ')
    for term in ("-is:starred", "-is:important", "-in:sent", "-in:drafts"):
        assert term in q.split()
    assert "in:anywhere" not in q  # Gmail's default excludes Spam and Trash


@pytest.mark.parametrize("bad", ['a"b@shop.com', "a b@shop.com", "{a@shop.com OR b@x.com}", "noat", "a@b"])
def test_sender_query_refuses_unsafe_addresses(bad):
    with pytest.raises(ValueError):
        sender_query(bad)


def found(sender="deals@shop.com", recipients=(ME, "a@example.net"), labels=("INBOX",)):
    domain = sender.rpartition("@")[2].split(".", sender.count(".") - 1)[-1]
    return Found("1", sender, domain, tuple(recipients), tuple(labels))


def reason(m, keep=()):
    return exclusion_reason(m, PAIRS, KeepList(KeepRule(l, v) for l, v in keep), ME, DOMAINS)


def test_chosen_sender_and_alias_may_be_trashed():
    assert reason(found()) == ""


@pytest.mark.parametrize("m, keep", [
    (found("deals@shop.com.evil.com"), ()),  # Gmail's from: matched loosely
    (found("other@shop.com"), ()),  # same company, sender not chosen
    (found(recipients=(ME, "b@example.net")), ()),  # same sender, another alias
    (found(recipients=(ME,)), ()),  # sent to your Gmail address, not the alias
    (found(), [("domain", "shop.com")]),
    (found(), [("sender", "deals@shop.com")]),
    (found(), [("alias", "a@example.net")]),
    (found(recipients=(ME, "a@example.net", "kept@example.net")), [("alias", "kept@example.net")]),
    (found(labels=("INBOX", "STARRED")), ()),
    (found(labels=("IMPORTANT",)), ()),
    (found(labels=("TRASH",)), ()),
    (found(labels=("SENT",)), ()),
])
def test_everything_else_is_left_alone(m, keep):
    assert reason(m, keep) != ""
