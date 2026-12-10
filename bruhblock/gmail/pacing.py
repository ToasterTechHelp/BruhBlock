"""Adaptive pacing for Gmail requests.

Back off sharply when Gmail rejects requests, speed up slowly while batches
succeed (the same idea as TCP congestion control).
"""

from __future__ import annotations

from bruhblock import config


class AdaptivePacer:
    def __init__(
        self,
        start: float | None = None,
        minimum: float | None = None,
        maximum: float | None = None,
        speedup: float | None = None,
        slowdown: float | None = None,
    ):
        # Defaults read config at call time so tests can override them.
        self.interval = config.PACE_START if start is None else start
        self.minimum = config.PACE_MIN if minimum is None else minimum
        self.maximum = config.PACE_MAX if maximum is None else maximum
        self.speedup = config.PACE_SPEEDUP if speedup is None else speedup
        self.slowdown = config.PACE_SLOWDOWN if slowdown is None else slowdown

    def record(self, rate_limited: bool) -> float:
        """Update after a batch; returns the new seconds-between-batches."""
        if rate_limited:
            self.interval = min(self.interval * self.slowdown, self.maximum)
        else:
            self.interval = max(self.interval * self.speedup, self.minimum)
        return self.interval
