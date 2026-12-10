"""Group cached messages into companies and subscriptions for the review page. Pure logic.

Company = the sender's registrable domain. Subscription = sender address + your
alias it was sent to + List-Id: one company can be subscribed at many aliases,
and each is unsubscribed separately. Kept messages are left out entirely.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from bruhblock.core import signals
from bruhblock.core.addresses import alias_for
from bruhblock.core.keep import KeepList


@dataclass(frozen=True)
class ReviewMessage:
    id: str
    internal_date: int  # ms since epoch
    from_name: str
    from_addr: str
    from_domain: str
    recipients: tuple[str, ...]
    labels: tuple[str, ...]
    one_click: bool
    has_unsub: bool  # any List-Unsubscribe header
    list_id: str
    subject: str


@dataclass(frozen=True)
class SubscriptionKey:
    sender: str
    alias: str
    list_id: str


@dataclass
class Subscription:
    key: SubscriptionKey
    count: int
    last_seen: int
    one_click: bool  # judged on the newest message: tokens in old emails can expire
    newest_id: str
    newest_subject: str


@dataclass
class SenderSummary:
    address: str
    name: str  # most common display name
    count: int
    last_seen: int
    written_to: bool


@dataclass
class AliasSummary:
    address: str  # '' = none of your addresses was in the recipients
    count: int


@dataclass
class Company:
    domain: str
    name: str  # most common sender display name
    count: int
    per_week: float
    pct_unread: float
    first_seen: int
    last_seen: int
    written_to: bool  # you've written to one of its exact sender addresses
    likely_transactional: bool
    one_click: str  # 'all' / 'some' / 'none' of its subscriptions
    is_new: bool  # first email arrived after your previous visit
    subscriptions: list[Subscription] = field(default_factory=list)
    senders: list[SenderSummary] = field(default_factory=list)
    aliases: list[AliasSummary] = field(default_factory=list)
    sample_subjects: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GroupingContext:
    keep: KeepList
    account: str  # your Gmail address ('' if not known yet)
    own_domains: tuple[str, ...]
    written_to: frozenset[str]  # addresses you've sent mail to
    now_ms: int
    previous_visit_ms: int | None  # None on the first visit: nothing is "new"
    window_days: int
    transactional_share: float


def _most_common(values: Iterable[str]) -> str:
    counts = Counter(v for v in values if v)
    return counts.most_common(1)[0][0] if counts else ""


def group_messages(messages: Iterable[ReviewMessage], ctx: GroupingContext) -> tuple[list[Company], int]:
    """Returns (companies, number of kept messages left out)."""
    by_domain: dict[str, list[ReviewMessage]] = defaultdict(list)
    kept = 0
    for m in messages:
        if ctx.keep.is_kept(m.from_addr, m.from_domain, m.recipients):
            kept += 1
        else:
            by_domain[m.from_domain].append(m)
    companies = [_company(domain, msgs, ctx) for domain, msgs in by_domain.items()]
    return companies, kept


def subscription_key(m, account: str, own_domains: tuple[str, ...]) -> SubscriptionKey:
    """The subscription a message belongs to. The review page (what gets ticked) and
    unsubscribe planning (which email's link to use) must agree on this exactly."""
    return SubscriptionKey(m.from_addr, alias_for(m.recipients, account, own_domains), m.list_id)


def _company(domain: str, msgs: list[ReviewMessage], ctx: GroupingContext) -> Company:
    msgs = sorted(msgs, key=lambda m: m.internal_date, reverse=True)  # newest first

    subs: dict[SubscriptionKey, list[ReviewMessage]] = defaultdict(list)
    senders: dict[str, list[ReviewMessage]] = defaultdict(list)
    aliases: Counter = Counter()
    for m in msgs:
        key = subscription_key(m, ctx.account, ctx.own_domains)
        subs[key].append(m)
        senders[m.from_addr].append(m)
        aliases[key.alias] += 1

    subscriptions = [
        Subscription(
            key=key,
            count=len(sm),
            last_seen=sm[0].internal_date,
            one_click=sm[0].one_click,
            newest_id=sm[0].id,
            newest_subject=sm[0].subject,
        )
        for key, sm in subs.items()
    ]
    subscriptions.sort(key=lambda s: (-s.count, s.key.sender, s.key.alias, s.key.list_id))

    sender_list = [
        SenderSummary(
            address=addr,
            name=_most_common(m.from_name for m in sm),
            count=len(sm),
            last_seen=sm[0].internal_date,
            written_to=addr in ctx.written_to,
        )
        for addr, sm in senders.items()
    ]
    sender_list.sort(key=lambda s: (-s.count, s.address))

    one_click = [s.one_click for s in subscriptions]
    first_seen = msgs[-1].internal_date
    flags = [
        signals.looks_transactional(m.subject, m.has_unsub, m.labels, m.from_addr in ctx.written_to)
        for m in msgs
    ]

    return Company(
        domain=domain,
        name=_most_common(m.from_name for m in msgs),
        count=len(msgs),
        per_week=signals.emails_per_week((m.internal_date for m in msgs), ctx.now_ms, ctx.window_days),
        pct_unread=signals.pct_unread([m.labels for m in msgs]),
        first_seen=first_seen,
        last_seen=msgs[0].internal_date,
        written_to=any(s.written_to for s in sender_list),
        likely_transactional=signals.likely_transactional(flags, ctx.transactional_share),
        one_click="all" if all(one_click) else "some" if any(one_click) else "none",
        is_new=ctx.previous_visit_ms is not None and first_seen > ctx.previous_visit_ms,
        subscriptions=subscriptions,
        senders=sender_list,
        aliases=sorted(
            (AliasSummary(a, n) for a, n in aliases.items()), key=lambda a: (-a.count, a.address)
        ),
        sample_subjects=[m.subject for m in msgs[:5]],
    )
