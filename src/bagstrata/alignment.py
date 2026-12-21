"""Explicit time-domain calibration and directed, reusable sample matching."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from math import sqrt
from typing import Literal

from .model import Sample

Domain = Literal["record", "stamp"]
Method = Literal["nearest", "previous", "next", "linear"]


@dataclass(frozen=True)
class Clock:
    """Affine conversion from target clock to source clock at an integer anchor."""

    anchor_ns: int
    offset_ns: int
    numerator: int
    denominator: int
    count: int
    span_ns: int
    rms_ns: float
    max_residual_ns: int

    @property
    def drift_ppm(self) -> float:
        return (self.numerator - self.denominator) * 1_000_000 / self.denominator

    def convert(self, ns: int) -> int:
        return (
            self.anchor_ns
            + self.offset_ns
            + round(Fraction((ns - self.anchor_ns) * self.numerator, self.denominator))
        )


def fit_clock(anchors: Iterable[tuple[int, int]]) -> Clock:
    """Fit target → source using explicitly corresponding events, never inferred pairs."""
    pairs = list(anchors)
    if len(pairs) < 3 or any(type(v) is not int for pair in pairs for v in pair):
        raise ValueError("provide at least three integer clock pairs")
    if any(len(pair) != 2 for pair in pairs):
        raise ValueError("expected target/source pairs")
    if any(a >= c or b >= d for (a, b), (c, d) in zip(pairs, pairs[1:])):
        raise ValueError("clock anchors must increase in both domains")
    x0, y0 = pairs[0]
    n = len(pairs)
    x = [a - x0 for a, _ in pairs]
    y = [b - y0 for _, b in pairs]
    sx, sy = sum(x), sum(y)
    slope = Fraction(
        n * sum(a * b for a, b in zip(x, y)) - sx * sy, n * sum(a * a for a in x) - sx * sx
    )
    intercept = round((sy - slope * sx) / n)
    errors = [b - intercept - round(a * slope) for a, b in zip(x, y)]
    return Clock(
        x0,
        y0 - x0 + intercept,
        slope.numerator,
        slope.denominator,
        n,
        x[-1],
        sqrt(sum(e * e for e in errors) / n),
        max(map(abs, errors)),
    )


@dataclass(frozen=True)
class Match:
    source_ns: int | None
    target_ns: tuple[int, ...]
    distance_ns: int | None
    values: Mapping[str, float]


@dataclass(frozen=True)
class Alignment:
    matches: list[Match]
    missing_targets: int
    coverage: float
    rms_ns: float | None
    max_ns: int | None
    confidence: str


def align(
    source: Iterable[Sample],
    target: Iterable[Sample],
    *,
    tolerance_ns: int,
    method: Method = "nearest",
    source_domain: Domain = "stamp",
    target_domain: Domain = "stamp",
    clock: Clock | None = None,
    fields: Iterable[str] = (),
) -> Alignment:
    """Match each source to target times expressed in the source domain."""
    if type(tolerance_ns) is not int or tolerance_ns < 0:
        raise ValueError("expected a nonnegative integer tolerance")
    if method not in ("nearest", "previous", "next", "linear"):
        raise ValueError("unknown alignment method")
    if any(d not in ("record", "stamp") for d in (source_domain, target_domain)):
        raise ValueError("unknown timestamp domain")
    if source_domain != target_domain and clock is None:
        raise ValueError("mixed domains require calibration anchors")
    continuous = set(fields)
    if method == "linear" and not continuous:
        raise ValueError("linear requires explicitly selected continuous fields")
    rows: list[tuple[int, Sample]] = []
    missing = 0
    for row in target:
        t = row.time_ns if target_domain == "record" else row.stamp_ns
        if t is None:
            missing += 1
        else:
            rows.append((clock.convert(t) if clock else t, row))
    rows.sort(key=lambda pair: pair[0])
    times = [t for t, _ in rows]
    matches: list[Match] = []
    extrapolated = False
    source_times: set[int] = set()
    target_times: set[int] = set()
    total = squared = worst = 0
    for sample in source:
        s = sample.time_ns if source_domain == "record" else sample.stamp_ns
        if s is None:
            matches.append(Match(None, (), None, {}))
            continue
        i = bisect_left(times, s)
        if i < len(rows) and times[i] == s:
            candidates = rows[i : i + 1]
        elif method == "linear":
            candidates = rows[i - 1 : i + 1] if 0 < i < len(rows) else []
        elif method == "previous":
            candidates = rows[i - 1 : i] if i else []
        elif method == "next":
            candidates = rows[i : i + 1]
        else:
            nearby = rows[max(0, i - 1) : i + 1]
            candidates = [min(nearby, key=lambda pair: abs(pair[0] - s))] if nearby else []
        distance = max((abs(t - s) for t, _ in candidates), default=None)
        if distance is None or distance > tolerance_ns:
            matches.append(Match(s, (), None, {}))
            continue
        values = dict(candidates[0][1].values)
        if len(candidates) == 2:
            (a, left), (b, right) = candidates
            weight = (s - a) / (b - a)
            values = {
                k: (1 - weight) * left.values[k] + weight * right.values[k]
                for k in sorted(continuous & left.values.keys() & right.values.keys())
            }
        if method == "linear":
            values = {k: v for k, v in values.items() if k in continuous}
            if values.keys() != continuous:
                matches.append(Match(s, (), None, {}))
                continue
        if clock and not extrapolated:
            for _, row in candidates:
                raw = row.time_ns if target_domain == "record" else row.stamp_ns
                if raw is not None and not 0 <= raw - clock.anchor_ns <= clock.span_ns:
                    extrapolated = True
                    break
        matched = tuple(t for t, _ in candidates)
        matches.append(Match(s, matched, distance, values))
        if len(source_times) < 3:
            source_times.add(s)
        if len(target_times) < 3:
            target_times.update(matched)
        total += 1
        squared += distance * distance
        worst = max(worst, distance)
    coverage = total / len(matches) if matches else 0.0
    rms = sqrt(squared / total) if total else None
    confidence = "insufficient"
    if len(source_times) >= 3 and len(target_times) >= 3:
        confidence = "partial" if missing or coverage < 1 else "complete"
        if clock and (clock.max_residual_ns > tolerance_ns or extrapolated):
            confidence = "uncertain"
    return Alignment(matches, missing, coverage, rms, worst if total else None, confidence)
