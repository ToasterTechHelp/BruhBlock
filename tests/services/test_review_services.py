import json
from datetime import date

from bruhblock import config
from bruhblock.core.grouping import SubscriptionKey
from bruhblock.core.parsing import parse_message
from bruhblock.db import repo
from bruhblock.services import keep, review
from tests.fakes.factories import ONE_CLICK_POST, fake_message

UNSUB = "<https://shop.com/u?t=1>"


def save(db, *messages):
    repo.save_messages(db, [parse_message(m) for m in messages])


def shop(i, sender="deals@shop.com", to="me@example.com, a@example.net", one_click=True, **kw):
    return fake_message(i, from_header=f"Shop <{sender}>", to=to, list_unsub=UNSUB,
                        unsub_post=ONE_CLICK_POST if one_click else "", **kw)


def setup(db):
    repo.set_meta(db, review.ACCOUNT_KEY, "me@example.com")
    review.set_own_domains(db, "example.net")


def other_mail(db, n=10):
    """Mail to other aliases, so a@example.net isn't on most messages (like real mail)."""
    save(db, *(shop(f"o{i}", f"x@other{i}.com", to=f"me@example.com, o{i}@example.net") for i in range(n)))


def test_keep_rule_is_normalized_saved_and_mirrored(db):
    keep.add_rule(db, "domain", " News.Shop.COM ", "my shop")
    assert [(r.level, r.value, r.note) for r in repo.keep_rules(db)] == [("domain", "shop.com", "my shop")]
    mirror = json.loads(config.KEEP_FILE.read_text())
    assert mirror == {"keep_rules": [{"level": "domain", "value": "shop.com", "note": "my shop"}]}

    keep.remove_rule(db, repo.keep_rules(db)[0].id)
    assert json.loads(config.KEEP_FILE.read_text()) == {"keep_rules": []}


def test_adding_the_same_rule_twice_keeps_one(db):
    keep.add_rule(db, "sender", "a@shop.com", "first")
    keep.add_rule(db, "sender", "A@shop.com")
    assert [(r.value, r.note) for r in repo.keep_rules(db)] == [("a@shop.com", "first")]


def test_load_groups_cached_mail_and_hides_kept(db):
    setup(db)
    save(db, shop(1), shop(2, "orders@shop.com"), shop(3, "x@bank.com"))
    keep.add_rule(db, "domain", "bank.com")
    data = review.load(db)
    assert [c.domain for c in data.companies] == ["shop.com"]
    assert data.kept_messages == 1 and data.total_messages == 3
    aliases = {s.key.alias for s in data.companies[0].subscriptions}
    assert aliases == {"a@example.net"}


def test_decide_later_hides_until_date(db):
    setup(db)
    save(db, shop(1))
    repo.set_later(db, "shop.com", "2026-02-01")
    assert review.load(db, today=date(2026, 1, 31)).hidden == {"shop.com": "2026-02-01"}
    assert review.load(db, today=date(2026, 2, 1)).hidden == {}


def test_mark_records_choice_for_reviewable_one_click_subscription(db):
    setup(db)
    save(db, shop(1))
    key = SubscriptionKey("deals@shop.com", "a@example.net", "")
    assert review.mark(db, "shop.com", key, True)
    assert repo.marked_subscriptions(db) == {key}
    assert review.mark(db, "shop.com", key, False)
    assert repo.marked_subscriptions(db) == set()


def test_mark_refused_for_kept_or_non_one_click_or_unknown(db):
    setup(db)
    save(db, shop(1), shop(2, "nope@other.com", one_click=False))
    other_mail(db)
    keep.add_rule(db, "alias", "a@example.net")
    kept = SubscriptionKey("deals@shop.com", "a@example.net", "")
    assert not review.mark(db, "shop.com", kept, True)

    keep.remove_rule(db, repo.keep_rules(db)[0].id)
    no_one_click = SubscriptionKey("nope@other.com", "a@example.net", "")
    assert not review.mark(db, "other.com", no_one_click, True)
    assert not review.mark(db, "shop.com", SubscriptionKey("ghost@shop.com", "", ""), True)
    assert repo.marked_subscriptions(db) == set()


def test_visits_roll_over_only_after_a_gap(db):
    review.record_visit(db, now=1_000_000)
    assert repo.get_meta(db, review.PREVIOUS_VISIT_KEY) is None
    review.record_visit(db, now=1_000_000 + 3600)  # restart within the same visit
    assert repo.get_meta(db, review.PREVIOUS_VISIT_KEY) is None
    later = 1_000_000 + config.VISIT_GAP_HOURS * 3600
    review.record_visit(db, now=later)
    assert repo.get_meta(db, review.PREVIOUS_VISIT_KEY) == "1000000"
    assert repo.get_meta(db, review.LAST_VISIT_KEY) == str(later)


def test_own_domains_unset_until_saved(db):
    assert review.own_domains(db) is None
    assert review.set_own_domains(db, "") == ()
    assert review.own_domains(db) == ()


def test_mark_all_ticks_only_one_click_subscriptions_and_clears_all(db):
    setup(db)
    save(db, shop(1, to="me@example.com, one@example.net"), shop(2, to="me@example.com, two@example.net"),
         shop(3, "plain@shop.com", one_click=False))
    assert review.mark_all(db, "shop.com", True) == 2
    assert {k.alias for k in repo.marked_subscriptions(db)} == {"one@example.net", "two@example.net"}
    assert review.mark_all(db, "shop.com", False) == 3
    assert repo.marked_subscriptions(db) == set()


def test_keep_rule_clears_unsubscribe_choices_it_covers(db):
    setup(db)
    save(db, shop(1), shop(2, "x@other.com"))
    other_mail(db)
    review.mark(db, "shop.com", SubscriptionKey("deals@shop.com", "a@example.net", ""), True)
    review.mark(db, "other.com", SubscriptionKey("x@other.com", "a@example.net", ""), True)
    keep.add_rule(db, "domain", "shop.com")
    assert repo.marked_subscriptions(db) == {SubscriptionKey("x@other.com", "a@example.net", "")}
    keep.add_rule(db, "alias", "a@example.net")
    assert repo.marked_subscriptions(db) == set()


def test_keeping_your_gmail_address_is_refused(db):
    setup(db)
    import pytest

    with pytest.raises(ValueError):
        keep.add_rule(db, "alias", "Me@Example.com")
    assert repo.keep_rules(db) == []


def test_decide_later_service(db):
    import pytest

    assert review.decide_later(db, "shop.com", "1 week", today=date(2026, 1, 1)) == "2026-01-08"
    with pytest.raises(ValueError):
        review.decide_later(db, "shop.com", "forever")


def test_gmail_address_refused_even_before_account_is_known(db):
    import pytest

    save(db, shop(1), shop(2, "x@other.com"))  # no account_email stored yet
    with pytest.raises(ValueError):
        keep.add_rule(db, "alias", "me@example.com")


def test_keep_clears_marks_when_a_message_has_several_aliases(db):
    setup(db)
    other_mail(db)
    save(db, shop(1, to="me@example.com, a@example.net, z@example.net"))
    key = SubscriptionKey("deals@shop.com", "a@example.net", "")  # alias = first alphabetically
    assert review.mark(db, "shop.com", key, True)
    keep.add_rule(db, "alias", "z@example.net")  # keeps the message via its other alias
    assert repo.marked_subscriptions(db) == set()


def test_loading_one_company_matches_the_full_load(db):
    setup(db)
    other_mail(db)
    save(db, shop(1, to="me@example.com, one@example.net"), shop(2, "news@shop.com"))
    keep.add_rule(db, "sender", "news@shop.com")
    full = review.company(review.load(db), "shop.com")
    _, single = review.load_company(db, "shop.com")
    assert single == full
    assert review.load_company(db, "nothing.com")[1] is None


def test_changing_your_domains_clears_ticks_whose_alias_changed(db):
    setup(db)
    save(db, shop(1, to="me@example.com, one@example.net"))
    assert review.mark_all(db, "shop.com", True) == 1
    review.set_own_domains(db, "example.org")  # one@example.net is no longer your alias
    assert repo.marked_subscriptions(db) == set()
