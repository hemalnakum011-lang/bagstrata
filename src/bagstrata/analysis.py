"""Per-topic statistics, shared silence windows and directed sensor synchronization."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

from .checks import Detector, discover
from .model import MS, SEC, Finding, Limit, Pair, Profile, Report, Sample, Trace, budget_ns


def _p95(values: list[int]) -> float | None:
    """Nearest-rank p95 in milliseconds."""
    if not values:
        return None
    # Callers own these scratch lists. Avoid copying a full topic for each percentile.
    values.sort()
    return values[math.ceil(0.95 * len(values)) - 1] / MS


def _stats(trace: Trace) -> dict[str, Any]:
    samples = trace.samples
    times = [s.time_ns for s in samples]
    first, last = min(times), max(times)
    intervals = [b - a for a, b in zip(times, times[1:]) if b >= a]
    offsets = [abs(s.time_ns - s.stamp_ns) for s in samples if s.stamp_ns is not None]
    return {
        "kind": samples[0].kind,
        "count": len(samples),
        "bytes": sum(s.size for s in samples),
        "first_ns": first,
        "last_ns": last,
        "rate_hz": (len(times) - 1) * SEC / (last - first) if last > first else None,
        "nominal_hz": SEC / trace.period_ns if trace.period_ns else None,
        "p95_gap_ms": _p95(intervals),
        "max_gap_ms": max(intervals) / MS if intervals else None,
        "stamped": len(offsets),
        "p95_abs_age_ms": _p95(offsets),
    }


def _overlaps(findings: Sequence[Finding]) -> Iterator[Finding]:
    """Sweep half-open gap intervals. Endpoints touching alone do not count."""
    edges: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for item in findings:
        if item.code == "gap":
            edges[item.start_ns].append((item.topics[0], 1))
            edges[item.end_ns].append((item.topics[0], -1))
    active: Counter[str] = Counter()
    previous = 0
    for now, events in sorted(edges.items()):
        if len(active) >= 2:
            yield Finding(
                "shared_gap",
                tuple(sorted(active)),
                previous,
                now,
                f"{(now - previous) / MS:.3f} ms of overlapping gaps",
            )
        for topic, delta in events:
            active[topic] += delta
            if active[topic] == 0:
                del active[topic]
        previous = now


def _sync(
    pair: Pair, groups: Mapping[str, list[Sample]], start: int, findings: list[Finding]
) -> dict[str, Any]:
    """Nearest-neighbor matching on header time with a reusable target index."""
    names = pair.source, pair.target
    source = groups.get(pair.source, [])
    target = groups.get(pair.target, [])
    stamps = sorted(s.stamp_ns for s in target if s.stamp_ns is not None)
    threshold = budget_ns(pair.max_skew_ms)
    distances = []
    outside = 0
    for sample in source:
        if sample.stamp_ns is None or not stamps:
            continue
        stamp = sample.stamp_ns
        i = bisect_left(stamps, stamp)
        skew = min(abs(t - stamp) for t in stamps[max(i - 1, 0) : i + 1])
        distances.append(skew)
        if skew > threshold:
            if outside == 0:
                first = last = sample.time_ns
            else:
                first = min(first, sample.time_ns)
                last = max(last, sample.time_ns)
            outside += 1
    if not distances or len(distances) != len(source) or len(stamps) != len(target):
        findings.append(
            Finding(
                "sync_unavailable",
                names,
                start,
                start,
                "missing topic or incomplete header coverage",
                "error",
            )
        )
    if outside:
        findings.append(
            Finding(
                "sync_skew",
                names,
                first,
                last,
                f"{outside}/{len(distances)} over {pair.max_skew_ms:g} ms "
                f"(worst {max(distances) / MS:.3f} ms)",
                "error",
            )
        )
    return {
        "source": pair.source,
        "target": pair.target,
        "matched": len(distances),
        "outside": outside,
        "p95_ms": _p95(distances),
        "max_ms": max(distances) / MS if distances else None,
    }


def analyze(
    samples: Iterable[Sample],
    profile: Profile | None = None,
    *,
    checks: Sequence[str] | None = None,
    registry: Mapping[str, Detector] | None = None,
) -> Report:
    """Analyze one recording. Input order matters. No payloads are retained."""
    config = profile or Profile()
    available = discover() if registry is None else registry
    selected = tuple(sorted(available)) if checks is None else tuple(checks)
    if len(set(selected)) != len(selected) or set(selected) - available.keys():
        raise ValueError("unknown or duplicate detector, see bagstrata checks")
    for name, limit in config.topics.items():
        if limit.max_gap_ms is not None and "gaps" not in selected:
            raise ValueError(f"{name}: max_gap_ms requires gaps")
        if limit.max_age_ms is not None and "age" not in selected:
            raise ValueError(f"{name}: max_age_ms requires age")
    groups: dict[str, list[Sample]] = defaultdict(list)
    for sample in samples:
        group = groups[sample.topic]
        if group and group[0].kind != sample.kind:
            raise ValueError(f"conflicting message types on {sample.topic}")
        group.append(sample)
    if not groups:
        raise ValueError("recording contains no messages")

    stats = {}
    findings: list[Finding] = []
    for name, group in sorted(groups.items()):
        trace = Trace.build(name, group, config.topics.get(name, Limit()))
        stats[name] = _stats(trace)
        errors = [s.time_ns for s in group if s.error]
        if errors:
            findings.append(
                trace.issue(
                    "decode",
                    min(errors),
                    max(errors),
                    f"{len(errors)} records with decoding issues",
                )
            )
        for detector in selected:
            for item in available[detector].run(trace):
                if item.level not in ("warning", "error") or item.start_ns > item.end_ns:
                    raise ValueError(f"invalid finding from {detector}")
                findings.append(item)
    start = min(s["first_ns"] for s in stats.values())
    end = max(s["last_ns"] for s in stats.values())
    for name in sorted(config.topics.keys() - stats.keys()):
        findings.append(
            Finding(
                "missing_topic",
                (name,),
                start,
                start,
                "required topic has no messages",
                "error",
            )
        )
    findings.extend(list(_overlaps(findings)))
    sync = [_sync(pair, groups, start, findings) for pair in config.sync]
    findings.sort(key=lambda f: (f.start_ns, f.end_ns, f.topics, f.code))
    return Report(start, end, stats, sync, findings, selected)


def compare(before: Report, after: Report) -> dict[str, Any]:
    """Compare recordings by topic, independent of their start times."""
    changes = {}
    for name in sorted(before.topics.keys() & after.topics.keys()):
        delta = {}
        for metric in ("rate_hz", "max_gap_ms", "p95_abs_age_ms"):
            a, b = before.topics[name][metric], after.topics[name][metric]
            delta[metric] = None if a is None or b is None else b - a
        changes[name] = delta
    counts = Counter(item.code for item in after.findings)
    counts.subtract(item.code for item in before.findings)
    return {
        "added": sorted(after.topics.keys() - before.topics.keys()),
        "removed": sorted(before.topics.keys() - after.topics.keys()),
        "delta": changes,
        "finding_delta": dict(sorted(counts.items())),
    }
