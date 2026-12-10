"""Adaptive pacing for Gmail requests.

Back off sharply when Gmail rejects requests, speed up slowly while batches
succeed (the same idea as TCP congestion control). Tuned via config.PACE_*.
"""

from __future__ import annotations

from bruhblock import config


class AdaptivePacer:
    def __init__(self):
        self.interval = config.PACE_START

    def record(self, rate_limited: bool) -> float:
        """Update after a batch; returns the new seconds-between-batches."""
        if rate_limited:
            self.interval = min(self.interval * config.PACE_SLOWDOWN, config.PACE_MAX)
        else:
            self.interval = max(self.interval * config.PACE_SPEEDUP, config.PACE_MIN)
        return self.interval
