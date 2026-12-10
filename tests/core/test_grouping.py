from bruhblock.core import review
from bruhblock.core.grouping import GroupingContext, ReviewMessage, SubscriptionKey, group_messages
from bruhblock.core.keep import KeepList, KeepRule

DAY = 86_400_000
NOW = 1_000 * DAY
ME = "me@gmail.com"


def msg(i, sender="deals@shop.com", alias="a@example.net", *, days_ago=1, list_id="",
        one_click=True, has_unsub=True, labels=("INBOX",), subject="Sale", name="Shop"):
    domain = sender.rpartition("@")[2].split(".", sender.count(".") - 1)[-1]
    return ReviewMessage(
        id=str(i), internal_date=NOW - days_ago * DAY, from_name=name, from_addr=sender,
        from_domain=domain, recipients=tuple(sorted(r for r in (ME, alias) if r)),
        labels=labels, one_click=one_click, has_unsub=has_unsub, list_id=list_id, subject=subject,
    )


def ctx(keep=(), written_to=(), previous_visit_ms=None):
    return GroupingContext(
        keep=KeepList(KeepRule(l, v) for l, v in keep), account=ME, own_domains=("example.net",),
        written_to=frozenset(written_to), now_ms=NOW, previous_visit_ms=previous_visit_ms,
        window_days=90, transactional_share=0.5,
    )


def group(messages, **kw):
    companies, kept = group_messages(messages, ctx(**kw))
    return {c.domain: c for c in companies}, kept


def test_one_company_per_registrable_domain():
    companies, _ = group([msg(1), msg(2, "news@mail.shop.com"), msg(3, "hi@other.com")])
    assert set(companies) == {"shop.com", "other.com"}
    assert companies["shop.com"].count == 2
    assert len(companies["shop.com"].senders) == 2


def test_subscription_per_sender_alias_and_list():
    companies, _ = group([
        msg(1, alias="one@example.net"), msg(2, alias="one@example.net"),
        msg(3, alias="two@example.net"),
        msg(4, alias="one@example.net", list_id="<promo.shop.com>"),
    ])
    keys = {(s.key.alias, s.key.list_id): s.count for s in companies["shop.com"].subscriptions}
    assert keys == {("one@example.net", ""): 2, ("two@example.net", ""): 1,
                    ("one@example.net", "<promo.shop.com>"): 1}
    assert {a.address: a.count for a in companies["shop.com"].aliases} == {
        "one@example.net": 3, "two@example.net": 1}


def test_subscription_one_click_judged_on_newest_email():
    companies, _ = group([msg(1, days_ago=1, one_click=True), msg(2, days_ago=30, one_click=False)])
    sub = companies["shop.com"].subscriptions[0]
    assert sub.one_click and sub.newest_id == "1"


def test_company_one_click_all_some_none():
    companies, _ = group([
        msg(1, alias="one@example.net"), msg(2, alias="two@example.net", one_click=False),
        msg(3, "a@all.com"), msg(4, "b@none.com", one_click=False),
    ])
    assert companies["shop.com"].one_click == "some"
    assert companies["all.com"].one_click == "all"
    assert companies["none.com"].one_click == "none"


def test_kept_messages_are_left_out_entirely():
    companies, kept = group(
        [msg(1), msg(2, "orders@shop.com"), msg(3, "hi@bank.com", alias="bank@example.net"),
         msg(4, "hi@kept.com")],
        keep=[("sender", "orders@shop.com"), ("alias", "bank@example.net"), ("domain", "kept.com")],
    )
    assert set(companies) == {"shop.com"}
    assert companies["shop.com"].count == 1
    assert [s.address for s in companies["shop.com"].senders] == ["deals@shop.com"]
    assert kept == 3


def test_kept_alias_removes_only_that_alias_from_a_company():
    companies, _ = group([msg(1, alias="one@example.net"), msg(2, alias="two@example.net")],
                         keep=[("alias", "two@example.net")])
    assert [s.key.alias for s in companies["shop.com"].subscriptions] == ["one@example.net"]


def test_signals_on_company():
    companies, _ = group(
        [msg(1, labels=("UNREAD",)), msg(2, days_ago=200), msg(3, "orders@shop.com",
         subject="Your receipt"), msg(4, "orders@shop.com", subject="Order confirmation")],
        written_to=["orders@shop.com"],
    )
    c = companies["shop.com"]
    assert c.pct_unread == 25
    assert round(c.per_week * 90 / 7) == 3  # 3 in the last 90 days
    assert c.written_to
    assert c.likely_transactional  # 2 of 4
    assert {s.address: s.written_to for s in c.senders} == {
        "orders@shop.com": True, "deals@shop.com": False}


def test_written_to_needs_the_exact_sender_address():
    companies, _ = group([msg(1)], written_to=["support@shop.com"])
    assert not companies["shop.com"].written_to


def test_new_means_first_email_after_previous_visit():
    visit = NOW - 5 * DAY
    companies, _ = group([msg(1, days_ago=1), msg(2, "a@old.com", days_ago=1),
                          msg(3, "a@old.com", days_ago=30)], previous_visit_ms=visit)
    assert companies["shop.com"].is_new
    assert not companies["old.com"].is_new
    first_visit, _ = group([msg(1)])
    assert not first_visit["shop.com"].is_new


def test_review_views_and_hidden_companies():
    companies, _ = group([msg(1), msg(2, "a@later.com"),
                          msg(3, "a@bank.com", has_unsub=False)])
    names = lambda view, **kw: {c.domain for c in review.select(list(companies.values()), view=view, **kw)}
    hidden = {"later.com"}
    assert names("review", hidden=hidden) == {"shop.com", "bank.com"}
    assert names("later", hidden=hidden) == {"later.com"}
    assert names("transactional", hidden=hidden) == {"bank.com"}
    assert names("promo", hidden=hidden) == {"shop.com"}
    marked = {SubscriptionKey("deals@shop.com", "a@example.net", "")}
    assert names("marked", marked=marked) == {"shop.com"}
    assert names("review", query="BANK") == {"bank.com"}


def test_review_sort_is_stable_and_respects_direction():
    by_domain, _ = group([msg(1), msg(2), msg(3, "a@b.com"), msg(4, "a@c.com")])
    companies = list(by_domain.values())
    assert [c.domain for c in review.sort(companies, "count")] == ["shop.com", "b.com", "c.com"]
    assert [c.domain for c in review.sort(companies, "domain", descending=False)] == [
        "b.com", "c.com", "shop.com"]
    assert review.sort(companies, "nonsense")[0].domain == "shop.com"
