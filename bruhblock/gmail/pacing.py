"""Adaptive pacing for Gmail requests.

Back off sharply when Gmail rejects requests, speed up slowly while batches
succeed (the same idea as TCP congestion control).
"""

from __future__ import annotations

from bruhblock import config


class AdaptivePacer:
    def __init__(
        self,
        start: float = config.PACE_START,
        minimum: float = config.PACE_MIN,
        maximum: float = config.PACE_MAX,
        speedup: float = config.PACE_SPEEDUP,
        slowdown: float = config.PACE_SLOWDOWN,
    ):
        self.interval = start
        self.minimum, self.maximum = minimum, maximum
        self.speedup, self.slowdown = speedup, slowdown

    def record(self, rate_limited: bool) -> float:
        """Update after a batch; returns the new seconds-between-batches."""
        if rate_limited:
            self.interval = min(self.interval * self.slowdown, self.maximum)
        else:
            self.interval = max(self.interval * self.speedup, self.minimum)
        return self.interval
