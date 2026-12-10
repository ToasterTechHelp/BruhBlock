from bruhblock.gmail.pacing import AdaptivePacer


def test_slows_down_when_rate_limited_and_speeds_up_when_clean():
    p = AdaptivePacer(start=1.0, minimum=0.2, maximum=60, speedup=0.5, slowdown=2.0)
    assert p.record(rate_limited=True) == 2.0
    assert p.record(rate_limited=False) == 1.0


def test_stays_within_bounds():
    p = AdaptivePacer(start=1.0, minimum=0.2, maximum=8, speedup=0.5, slowdown=2.0)
    for _ in range(10):
        p.record(rate_limited=True)
    assert p.interval == 8
    for _ in range(20):
        p.record(rate_limited=False)
    assert p.interval == 0.2
