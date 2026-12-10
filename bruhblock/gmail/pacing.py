"""Pacing for Gmail requests.

Gmail's per-user quota is a budget of units per minute. Spending past it makes
every request fail until the minute resets, so the fastest pace is set from the
budget (config.QUOTA_*) rather than discovered by hitting the limit. If Gmail
still pushes back (other apps share the quota, or the real limit is lower), the
interval grows moderately and shrinks back toward the budget pace after clean
batches.
"""

from __future__ import annotations

from bruhblock import config


def budget_interval() -> float:
    """Seconds between batches that keeps message fetches within the quota target."""
    units_per_second = config.QUOTA_UNITS_PER_MINUTE * config.QUOTA_TARGET / 60
    return config.BATCH_SIZE * config.GET_COST_UNITS / units_per_second


class AdaptivePacer:
    def __init__(self):
        self.floor = budget_interval()
        self.interval = self.floor

    def record(self, rate_limited: bool) -> float:
        """Update after a batch; returns the new seconds-between-batches."""
        if rate_limited:
            self.interval = min(self.interval * config.PACE_SLOWDOWN, config.PACE_MAX)
        else:
            self.interval = max(self.interval * config.PACE_SPEEDUP, self.floor)
        return self.interval
