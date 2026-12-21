"""Chronological incident windows built exclusively from existing findings."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from .model import Report, Sample


def incidents(report: Report, gap_ns: int = 0) -> list[dict[str, Any]]:
    """Group connected closed intervals, recording evidence for each join."""
    if type(gap_ns) is not int or gap_ns < 0:
        raise ValueError("gap_ns must be a nonnegative integer")
    windows: list[dict[str, Any]] = []
    events = report.findings
    order = sorted(range(len(events)), key=lambda i: (events[i].start_ns, events[i].end_ns, i))
    frontier = 0
    for i in order:
        event = events[i]
        if not windows or event.start_ns > events[frontier].end_ns + gap_ns:
            window: dict[str, Any] = {
                "id": len(windows) + 1,
                "start_ns": event.start_ns,
                "earliest_index": i,
                "indices": [],
                "relationships": [],
            }
            windows.append(window)
            frontier = i
        else:
            prior = events[frontier]
            delta = event.start_ns - prior.end_ns
            window["relationships"].append(
                {
                    "from_index": frontier,
                    "to_index": i,
                    "relation": "overlap" if delta < 0 else "touch" if delta == 0 else "near",
                    "separation_ns": max(0, delta),
                    "overlap_ns": max(0, min(event.end_ns, prior.end_ns) - event.start_ns),
                    "common_topics": sorted(set(prior.topics).intersection(event.topics)),
                }
            )
            if event.end_ns > prior.end_ns:
                frontier = i
        window["indices"].append(i)
        window["end_ns"] = events[frontier].end_ns
    for window in windows:
        window["duration_ns"] = window["end_ns"] - window["start_ns"]
        window["topics"] = sorted({t for i in window["indices"] for t in events[i].topics})
    return windows


def extract(samples: Iterable[Sample], start_ns: int, end_ns: int) -> Iterator[Sample]:
    """Select an inclusive absolute window, preserving file order despite reversals."""
    if type(start_ns) is not int or type(end_ns) is not int or start_ns > end_ns:
        raise ValueError("expected ordered integer window boundaries")
    for sample in samples:
        if start_ns <= sample.time_ns <= end_ns:
            yield sample
