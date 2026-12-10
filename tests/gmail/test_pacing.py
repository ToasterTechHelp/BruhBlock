import pytest

from bruhblock import config
from bruhblock.gmail.pacing import AdaptivePacer, budget_interval


@pytest.fixture(autouse=True)
def pacing_settings(monkeypatch):
    for name, value in dict(BATCH_SIZE=25, QUOTA_UNITS_PER_MINUTE=15_000, GET_COST_UNITS=5,
                            QUOTA_TARGET=0.8, PACE_MAX=8, PACE_SPEEDUP=0.5,
                            PACE_SLOWDOWN=2.0, PACE_FLOOR_RAISE=1.2).items():
        monkeypatch.setattr(config, name, value)


def test_budget_interval_keeps_fetches_under_quota_target():
    # 25 messages x 5 units every 0.625 s = 12,000 units/min = 80% of 15,000.
    assert budget_interval() == pytest.approx(0.625)
    units_per_minute = 60 / budget_interval() * config.BATCH_SIZE * config.GET_COST_UNITS
    assert units_per_minute <= config.QUOTA_UNITS_PER_MINUTE * config.QUOTA_TARGET + 1e-6


def test_starts_at_budget_pace():
    assert AdaptivePacer().interval == pytest.approx(0.625)


def test_slows_down_when_rate_limited_and_recovers_when_clean():
    p = AdaptivePacer()
    assert p.record(rate_limited=True) == pytest.approx(1.25)
    assert p.record(rate_limited=True) == pytest.approx(2.5)
    assert p.record(rate_limited=False) == pytest.approx(1.5)  # floor: 1.25 refused x 1.2


def test_recovery_stops_short_of_the_pace_that_was_refused():
    p = AdaptivePacer()
    p.record(rate_limited=True)  # refused at 0.625 s
    for _ in range(20):
        p.record(rate_limited=False)
    assert p.interval == pytest.approx(0.625 * 1.2)


def test_never_faster_than_budget_or_slower_than_max():
    p = AdaptivePacer()
    for _ in range(20):
        p.record(rate_limited=False)
    assert p.interval == pytest.approx(0.625)
    for _ in range(10):
        p.record(rate_limited=True)
    assert p.interval == 8
