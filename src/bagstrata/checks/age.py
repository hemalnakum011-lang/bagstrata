"""Group contiguous violations of a configured absolute time offset."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import groupby

from ..model import MS, Finding, Sample, Trace, budget_ns

SUMMARY = "Absolute recorder-to-header offset beyond max_age_ms, including future stamps."


def _offset(sample: Sample) -> int:
    return sample.time_ns - sample.stamp_ns if sample.stamp_ns is not None else 0


def run(trace: Trace) -> Iterator[Finding]:
    """Fail closed if the requested clock comparison cannot be performed."""
    budget = trace.limit.max_age_ms
    if budget is None:
        return
    threshold = budget_ns(budget)
    for outside, group in groupby(trace.samples, key=lambda s: abs(_offset(s)) > threshold):
        if not outside:
            continue
        peak = 0
        for count, sample in enumerate(group, 1):
            if count == 1:
                start = end = sample.time_ns
            else:
                start = min(start, sample.time_ns)
                end = max(end, sample.time_ns)
            peak = max(peak, _offset(sample), key=abs)
        yield trace.issue(
            "age",
            start,
            end,
            f"{count} outside ±{budget:g} ms, worst offset {peak / MS:+.3f} ms",
            "error",
        )
    missing = low = high = 0
    for row in trace.samples:
        if row.stamp_ns is None:
            low = min(low, row.time_ns) if missing else row.time_ns
            high = max(high, row.time_ns) if missing else row.time_ns
            missing += 1
    if missing:
        yield trace.issue(
            "age_unavailable",
            low,
            high,
            f"{missing} records without a decoded stamp",
            "error",
        )
