"""Public data model. All absolute times and interval boundaries are integer ns."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from statistics import median
from typing import Any

MS = 1_000_000
SEC = 1_000_000_000


def budget_ns(milliseconds: float) -> int:
    """Floor decimal budgets to the largest allowed whole nanosecond."""
    return int(Decimal(str(milliseconds)) * MS)


@dataclass(frozen=True)
class Sample:
    """Metadata and selected numeric fields, never an opaque sensor payload."""

    topic: str
    time_ns: int
    stamp_ns: int | None = None
    size: int = 0
    kind: str = ""
    frame: str | None = None
    values: Mapping[str, float] = field(default_factory=dict)
    error: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.topic, str) or not self.topic.strip():
            raise ValueError("expected a nonempty topic")
        for value in (self.time_ns, self.stamp_ns if self.stamp_ns is not None else 0):
            if type(value) is not int or not -(2**63) <= value < 2**64:
                raise ValueError("expected integer nanoseconds")
        if type(self.size) is not int or not 0 <= self.size < 2**64:
            raise ValueError("expected nonnegative byte count")
        if not isinstance(self.kind, str) or not isinstance(self.error, str):
            raise ValueError("expected text kind and error")
        if self.frame is not None and not isinstance(self.frame, str):
            raise ValueError("expected text frame")
        if not isinstance(self.values, Mapping) or any(
            not isinstance(k, str) or type(v) not in (float, int) or not math.isfinite(v)
            for k, v in self.values.items()
        ):
            raise ValueError("expected named finite numeric values")


@dataclass(frozen=True)
class Limit:
    """Configured topics must occur. Omitted budgets disable that particular test."""

    hz: float | None = None
    max_gap_ms: float | None = None
    max_age_ms: float | None = None

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if value is not None:
                positive(name, value)


def positive(name: str, value: float) -> None:
    if type(value) not in (float, int) or not 1e-9 <= value <= 1e12:
        raise ValueError(f"{name} must be numeric between 1e-9 and 1e12")


@dataclass(frozen=True)
class Pair:
    """Each source stamp must have a nearby target stamp. Matches can be reused."""

    source: str
    target: str
    max_skew_ms: float

    def __post_init__(self) -> None:
        if not all(isinstance(n, str) and n.strip() for n in (self.source, self.target)):
            raise ValueError("expected two topic names")
        if self.source == self.target:
            raise ValueError("sync requires distinct topics")
        positive("max_skew_ms", self.max_skew_ms)


@dataclass(frozen=True)
class Profile:
    topics: Mapping[str, Limit] = field(default_factory=dict)
    sync: tuple[Pair, ...] = ()

    @classmethod
    def parse(cls, data: object) -> Profile:
        """Validate a JSON profile, refusing unknown keys and ambiguous pairs."""
        if not isinstance(data, dict) or set(data) - {"topics", "sync"}:
            raise ValueError("expected a profile with topics and/or sync")
        topics, sync = data.get("topics", {}), data.get("sync", [])
        if not isinstance(topics, dict) or not isinstance(sync, list):
            raise ValueError("expected a topics object and a sync array")
        if any(not isinstance(n, str) or not n.strip() for n in topics):
            raise ValueError("invalid topic name")
        for options in topics.values():
            if not isinstance(options, dict) or any(v is None for v in options.values()):
                raise ValueError("expected a topic object with numeric limits")
        try:
            limits = {name: Limit(**opts) for name, opts in topics.items()}
            pairs = tuple(Pair(**p) for p in sync)
        except TypeError as exc:
            raise ValueError(f"invalid profile: {exc}") from exc
        if len({(p.source, p.target) for p in pairs}) != len(pairs):
            raise ValueError("duplicate sync pair")
        return cls(limits, pairs)


@dataclass(frozen=True)
class Finding:
    code: str
    topics: tuple[str, ...]
    start_ns: int
    end_ns: int
    detail: str
    level: str = "warning"


@dataclass(frozen=True)
class Trace:
    """One topic in file order, with a configured or inferred nominal period."""

    topic: str
    samples: Sequence[Sample]
    limit: Limit
    period_ns: float | None

    @classmethod
    def build(cls, name: str, samples: list[Sample], limit: Limit) -> Trace:
        steps = [
            b.time_ns - a.time_ns for a, b in zip(samples, samples[1:]) if b.time_ns > a.time_ns
        ]
        # Avoid guessing a cadence from a single pair or a tiny burst.
        period = SEC / limit.hz if limit.hz else median(steps) if len(steps) >= 4 else None
        return cls(name, tuple(samples), limit, period)

    def issue(
        self, code: str, start: int, end: int, detail: str, level: str = "warning"
    ) -> Finding:
        return Finding(code, (self.topic,), min(start, end), max(start, end), detail, level)


@dataclass(frozen=True)
class Report:
    start_ns: int
    end_ns: int
    topics: dict[str, dict[str, Any]]
    sync: list[dict[str, Any]]
    findings: list[Finding]
    checks: tuple[str, ...]
    schema: int = 1

    def failed(self, threshold: str = "error") -> bool:
        if threshold not in ("warning", "error", "never"):
            raise ValueError("expected warning, error or never")
        return any(threshold in ("warning", item.level) for item in self.findings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
