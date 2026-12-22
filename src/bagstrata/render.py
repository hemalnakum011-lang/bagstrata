"""Render portable reports. Browser coordinates use relative seconds, never epoch ns."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from importlib.resources import files
from typing import Any

from .model import SEC, Report, Sample


def text(report: Report) -> str:
    """Human-readable summary. Limit the terminal listing only."""
    lines = [
        f"{(report.end_ns - report.start_ns) / SEC:.3f} s | {len(report.topics)} topics "
        f"| {len(report.findings)} findings"
    ]
    for name, topic in report.topics.items():
        lines.append(
            f"{name!a}: {topic['count']} messages, "
            f"{topic['stamped']} stamped, max gap {topic['max_gap_ms']} ms"
        )
    for item in report.findings[:50]:
        when = (item.start_ns - report.start_ns) / SEC
        names = ", ".join(map(ascii, item.topics))
        lines.append(f"{when:9.3f}s {item.level} {item.code} {names}  {item.detail}")
    if len(report.findings) > 50:
        lines.append("Showing first 50 findings. Use --json for the full report.")
    return "\n".join(lines)


def _plots(report: Report, samples: Iterable[Sample]) -> dict[str, Any]:
    """Keep two extrema per occupied time bucket and exact counts in log-scale bins."""
    previous: dict[str, int] = {}
    hist: dict[str, list[int]] = {}
    series: dict[tuple[str, str], dict[int, list[tuple[int, float]]]] = {}
    span = report.end_ns - report.start_ns + 1
    limited = False
    for sample in samples:
        name = sample.topic
        if name not in report.topics:
            continue
        t = sample.time_ns
        if not report.start_ns <= t <= report.end_ns:
            raise ValueError("plot sample outside report span")
        if name in previous and t > previous[name]:
            bins = hist.setdefault(name, [0] * 66)
            bins[(t - previous[name]).bit_length() - 1] += 1
        previous[name] = t
        bucket = (t - report.start_ns) * 600 // span
        values = [("value · " + key, value) for key, value in sample.values.items()]
        if sample.stamp_ns is not None:
            values.insert(0, ("offset (ms)", (t - sample.stamp_ns) / 1e6))
        for label, value in values:
            key = name, label
            if key not in series:
                if len(series) >= 64:
                    limited = True
                    continue
                series[key] = {}
            bins_by_time = series[key]
            if bucket not in bins_by_time:
                bins_by_time[bucket] = [(t, value)] * 2
            else:
                pair = bins_by_time[bucket]
                if value < pair[0][1]:
                    pair[0] = (t, value)
                if value >= pair[1][1]:
                    pair[1] = (t, value)
    plots = []
    for (name, label), groups in series.items():
        points = [
            [(t - report.start_ns) / SEC, v]
            for b in sorted(groups)
            for t, v in sorted(set(groups[b]))
        ]
        plots.append([name, label, points])
    return {"plots": plots, "hist": hist, "limited": limited}


def html(report: Report, samples: Iterable[Sample] | None = None) -> str:
    """Render a standalone investigation page with optional bounded telemetry previews."""
    from .incidents import incidents

    def relative(ns: int) -> float:
        return (ns - report.start_ns) / SEC

    preview = report.findings[:20000]
    windows = incidents(replace(report, findings=preview))
    view: dict[str, Any] = {
        "duration": relative(report.end_ns),
        "start": str(report.start_ns),
        "topics": [
            [
                name,
                s["count"],
                relative(s["first_ns"]),
                relative(s["last_ns"]),
                s["rate_hz"],
                s["max_gap_ms"],
                s["stamped"],
            ]
            for name, s in report.topics.items()
        ],
        "sync": report.sync,
        "total": len(report.findings),
        "errors": sum(f.level == "error" for f in report.findings),
        "events": [
            [
                relative(f.start_ns),
                relative(f.end_ns),
                f.code,
                f.level,
                f.topics,
                f.detail,
                str(f.start_ns),
                str(f.end_ns),
            ]
            for f in preview
        ],
        "incidents": [
            [i["id"], relative(i["start_ns"]), relative(i["end_ns"])] for i in windows[:1000]
        ],
        "incidents_limited": len(windows) > 1000,
        **_plots(report, samples if samples is not None else ()),
    }
    template = files("bagstrata").joinpath("report.html").read_text(encoding="utf-8")
    encoded = json.dumps(view, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("/*REPORT_DATA*/", encoded)
