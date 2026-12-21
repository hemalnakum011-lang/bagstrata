"""Find silent intervals in recorder time."""

from __future__ import annotations

from collections.abc import Iterator
from fractions import Fraction

from ..model import MS, SEC, Finding, Trace, budget_ns

SUMMARY = "Recorder gaps beyond a budget or three nominal periods."


def run(trace: Trace) -> Iterator[Finding]:
    """A configured budget overrides the cadence heuristic, including on sparse topics."""
    budget = trace.limit.max_gap_ms
    threshold: float
    period = trace.period_ns
    if budget is not None:
        threshold = budget_ns(budget)
    elif trace.limit.hz is not None:
        # An interval equal to exactly three periods must pass.
        threshold = (3 * SEC) // Fraction(str(trace.limit.hz))
    elif period is not None:
        threshold = 3 * period
    else:
        return
    rows = iter(trace.samples)
    previous = next(rows)
    for right in rows:
        left, previous = previous, right
        delta = right.time_ns - left.time_ns
        if delta <= threshold:
            continue
        detail = f"{delta / MS:.3f} ms between records (limit {threshold / MS:.3f} ms)"
        if period:
            skipped = max(0, round(delta / period) - 1)
            detail += f", about {skipped} missing at nominal cadence"
        yield trace.issue(
            "gap",
            left.time_ns,
            right.time_ns,
            detail,
            "error" if budget is not None else "warning",
        )
