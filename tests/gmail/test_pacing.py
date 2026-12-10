import pytest

from bruhblock import config
from bruhblock.gmail.pacing import AdaptivePacer


@pytest.fixture(autouse=True)
def pacing_settings(monkeypatch):
    for name, value in dict(PACE_START=1.0, PACE_MIN=0.2, PACE_MAX=8, PACE_SPEEDUP=0.5,
                            PACE_SLOWDOWN=2.0).items():
        monkeypatch.setattr(config, name, value)


def test_slows_down_when_rate_limited_and_speeds_up_when_clean():
    p = AdaptivePacer()
    assert p.record(rate_limited=True) == 2.0
    assert p.record(rate_limited=False) == 1.0


def test_stays_within_bounds():
    p = AdaptivePacer()
    for _ in range(10):
        p.record(rate_limited=True)
    assert p.interval == 8
    for _ in range(20):
        p.record(rate_limited=False)
    assert p.interval == 0.2
