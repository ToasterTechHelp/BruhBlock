from bruhblock.core import review
from bruhblock.core.grouping import SubscriptionKey
from tests.core.test_grouping import group, msg


def test_company_is_done_when_all_one_click_subscriptions_are_handled():
    companies, _ = group([msg(1, list_id="a"), msg(2, list_id="b"), msg(3, "x@shop.com", one_click=False)])
    shop = companies["shop.com"]
    a = SubscriptionKey("deals@shop.com", "a@example.net", "a")
    b = SubscriptionKey("deals@shop.com", "a@example.net", "b")
    assert not review.is_done(shop, {a})
    assert review.is_done(shop, {a, b})  # the non-one-click one can't be acted on


def test_company_without_one_click_is_never_done():
    companies, _ = group([msg(1, one_click=False)])
    assert not review.is_done(companies["shop.com"], set())


def test_done_companies_leave_every_view():
    companies, _ = group([msg(1), msg(2, "hi@other.com")])
    rows = list(companies.values())
    for view in review.VIEWS:
        assert "shop.com" not in {c.domain for c in review.select(rows, view=view, done={"shop.com"})}
    assert [c.domain for c in review.select(rows, done={"shop.com"})] == ["other.com"]
