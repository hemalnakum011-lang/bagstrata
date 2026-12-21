"""Separate recorder reordering from sensor time anomalies."""

from __future__ import annotations

from collections.abc import Iterator

from ..model import MS, Finding, Trace

SUMMARY = "Recorder time reversals and repeated or decreasing header stamps."


def run(trace: Trace) -> Iterator[Finding]:
    """Compare adjacent records without sorting away time travel."""
    previous = None
    for current in trace.samples:
        if previous is not None:
            a, b = previous.time_ns, current.time_ns
            if b < a:
                yield trace.issue(
                    "record_rewind", a, b, f"recorder time moved back {(a - b) / MS:.3f} ms"
                )
            first, second = previous.stamp_ns, current.stamp_ns
            if first is not None and second is not None:
                if second < first:
                    yield trace.issue(
                        "stamp_rewind",
                        a,
                        b,
                        f"header moved back {(first - second) / MS:.3f} ms",
                    )
                elif second == first:
                    yield trace.issue("stamp_repeat", a, b, "identical adjacent header stamps")
        previous = current
