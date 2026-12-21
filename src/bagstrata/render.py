"""Render portable reports. Browser coordinates use relative seconds, never epoch ns."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

from .model import SEC, Report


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
        lines.append("Showing first 50 findings. Use --json or --html for the full report.")
    return "\n".join(lines)


def html(report: Report) -> str:
    """Embed only derived statistics and escaped finding data in a static page."""

    def relative(ns: int) -> float:
        return (ns - report.start_ns) / SEC

    view: dict[str, Any] = {
        "duration": relative(report.end_ns),
        "start": str(report.start_ns),
        "topics": {
            name: {
                **stats,
                "start": relative(stats["first_ns"]),
                "end": relative(stats["last_ns"]),
            }
            for name, stats in report.topics.items()
        },
        "sync": report.sync,
        "events": [
            [relative(f.start_ns), relative(f.end_ns), f.code, f.level, f.topics, f.detail]
            for f in report.findings
        ],
    }
    template = files("bagstrata").joinpath("report.html").read_text(encoding="utf-8")
    encoded = json.dumps(view, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("/*REPORT_DATA*/", encoded)
