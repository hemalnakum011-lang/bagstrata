"""Temporary chunk storage and exact order statistics for bounded-cache analysis."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, overload

from .model import MS, SEC, Limit, Sample, Trace

Progress = Callable[[int], None]


def select_samples(
    samples: Iterable[Sample],
    *,
    topics: Sequence[str] | None = None,
    start_ns: int | None = None,
    end_ns: int | None = None,
    progress: Progress | None = None,
) -> Iterator[Sample]:
    """Select absolute recorder times inclusively, reporting input rows scanned."""
    if start_ns is not None and end_ns is not None and start_ns > end_ns:
        raise ValueError("start_ns exceeds end_ns")
    allowed = set(topics) if topics is not None else None
    count = 0
    for count, row in enumerate(samples, 1):
        if progress and count % 10000 == 0:
            progress(count)
        if allowed is not None and row.topic not in allowed:
            continue
        if start_ns is not None and row.time_ns < start_ns:
            continue
        if end_ns is None or row.time_ns <= end_ns:
            yield row
    if progress and (not count or count % 10000):
        progress(count)


def _key(value: int) -> bytes:
    # Signed 64-bit epochs and unsigned 64-bit epochs can differ by 65 bits.
    return (value + 2**63).to_bytes(9, "big")


def _value(key: bytes) -> int:
    return int.from_bytes(key, "big") - 2**63


class Distribution:
    """Weighted exact quantiles with bounded in-memory aggregation."""

    def __init__(self, db: sqlite3.Connection, key: str):
        self.db = db
        self.key = key
        self.pending: Counter[int] = Counter()
        self.count = 0
        self.maximum = 0

    def append(self, value: int) -> None:
        self.pending[value] += 1
        self.count += 1
        self.maximum = max(value, self.maximum)

    def flush(self) -> None:
        self.db.executemany(
            "INSERT INTO hist VALUES(?,?,?) ON CONFLICT(k,v) DO UPDATE SET n=n+excluded.n",
            ((self.key, _key(v), n) for v, n in self.pending.items()),
        )
        self.pending.clear()

    def rank(self, rank: int) -> int:
        """One-based order statistic after flushing."""
        for val, n in self.db.execute("SELECT v,n FROM hist WHERE k=? ORDER BY v", (self.key,)):
            rank -= n
            if rank <= 0:
                return _value(val)
        raise ValueError("invalid distribution rank")

    def p95(self) -> float | None:
        return self.rank((95 * self.count + 99) // 100) / MS if self.count else None


class Series(Sequence[Sample]):
    """Per-topic ordered samples. Iteration decodes one chunk at a time."""

    def __init__(self, db: sqlite3.Connection, index: int, row: Sample, target: bool):
        self.db = db
        self.topic_id = index
        self.target = target
        self.topic = row.topic
        self.kind = row.kind
        self.pending: list[tuple[Any, ...]] = []
        self.length = self.size = self.zeros = self.errors = 0
        self.first = self.last = self.previous = row.time_ns
        self.error_first = self.error_last = 0
        self.gaps = Distribution(db, f"g{index}")
        self.ages = Distribution(db, f"a{index}")

    def append(self, row: Sample) -> None:
        if row.kind != self.kind:
            raise ValueError(f"conflicting message types on {row.topic}")
        t = row.time_ns
        if self.length and t >= self.previous:
            self.gaps.append(t - self.previous)
            self.zeros += int(t == self.previous)
        self.previous = t
        self.first = min(self.first, t)
        self.last = max(self.last, t)
        self.length += 1
        self.size += row.size
        if row.stamp_ns is not None:
            self.ages.append(abs(t - row.stamp_ns))
        if row.error:
            self.error_first = min(self.error_first, t) if self.errors else t
            self.error_last = max(self.error_last, t) if self.errors else t
            self.errors += 1
        self.pending.append((t, row.stamp_ns, row.size, row.frame, dict(row.values), row.error))

    def flush(self) -> None:
        if self.target:
            self.db.executemany(
                "INSERT OR IGNORE INTO stamps VALUES(?,?)",
                ((self.topic_id, _key(r[1])) for r in self.pending if r[1] is not None),
            )
        self.db.execute(
            "INSERT INTO chunks VALUES(?,?,?)",
            (
                self.topic_id,
                self.length - len(self.pending),
                json.dumps(self.pending, separators=(",", ":")),
            ),
        )
        self.pending.clear()
        self.gaps.flush()
        self.ages.flush()

    def nearest(self, stamp: int) -> int:
        args = self.topic_id, _key(stamp)
        rows = self.db.execute(
            """SELECT max(t) FROM stamps WHERE id=? AND t<=?
        UNION ALL SELECT min(t) FROM stamps WHERE id=? AND t>=?""",
            args + args,
        )
        return min(abs(_value(t) - stamp) for (t,) in rows if t is not None)

    def trace(self, limit: Limit) -> Trace:
        n = self.gaps.count - self.zeros
        period = None
        if limit.hz:
            period = SEC / limit.hz
        elif n >= 4:
            mid = self.zeros + (n + 1) // 2
            left = self.gaps.rank(mid)
            period = left if n % 2 else (left + self.gaps.rank(mid + 1)) / 2
        return Trace(self.topic, self, limit, period)

    def stats(self, trace: Trace) -> dict[str, Any]:
        span = self.last - self.first
        return dict(
            kind=self.kind,
            count=self.length,
            bytes=self.size,
            first_ns=self.first,
            last_ns=self.last,
            rate_hz=(self.length - 1) * SEC / span if span else None,
            nominal_hz=SEC / trace.period_ns if trace.period_ns else None,
            p95_gap_ms=self.gaps.p95(),
            max_gap_ms=self.gaps.maximum / MS if self.gaps.count else None,
            stamped=self.ages.count,
            p95_abs_age_ms=self.ages.p95(),
        )

    def __len__(self) -> int:
        return self.length

    def _decode(self, r: list[Any]) -> Sample:
        return Sample(self.topic, r[0], r[1], r[2], self.kind, r[3], r[4], r[5])

    def __iter__(self) -> Iterator[Sample]:
        for (body,) in self.db.execute(
            "SELECT body FROM chunks WHERE id=? ORDER BY pos", (self.topic_id,)
        ):
            yield from map(self._decode, json.loads(body))

    @overload
    def __getitem__(self, i: int) -> Sample: ...
    @overload
    def __getitem__(self, i: slice) -> tuple[Sample, ...]: ...
    def __getitem__(self, i: int | slice) -> Sample | tuple[Sample, ...]:
        if isinstance(i, slice):
            return tuple(self[j] for j in range(*i.indices(self.length)))
        if i < 0:
            i += self.length
        if not 0 <= i < self.length:
            raise IndexError(i)
        pos, body = self.db.execute(
            "SELECT pos,body FROM chunks WHERE id=? AND pos<=? ORDER BY pos DESC LIMIT 1",
            (self.topic_id, i),
        ).fetchone()
        return self._decode(json.loads(body)[i - pos])


@contextmanager
def indexed(
    rows: Iterable[Sample], budget: int, directory: str | None, targets: set[str]
) -> Iterator[dict[str, Series]]:
    """Disposable index; durability disabled because the original remains authoritative."""
    if type(budget) is not int or not 1 <= budget <= 1048576:
        raise ValueError("memory_mb must be between 1 and 1048576")
    try:
        with (
            TemporaryDirectory(dir=directory) as folder,
            closing(sqlite3.connect(Path(folder) / "samples.db")) as db,
        ):
            db.executescript(f"""
            PRAGMA cache_size=-{budget * 1024};
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE chunks(id INTEGER,pos INTEGER,body TEXT,
                PRIMARY KEY(id,pos)) WITHOUT ROWID;
            CREATE TABLE hist(k TEXT,v BLOB,n INTEGER,PRIMARY KEY(k,v)) WITHOUT ROWID;
            CREATE TABLE stamps(id INTEGER,t BLOB,PRIMARY KEY(id,t)) WITHOUT ROWID;
            """)
            groups: dict[str, Series] = {}
            active: dict[str, Series] = {}
            for pos, row in enumerate(rows, 1):
                group = groups.get(row.topic)
                if group is None:
                    group = groups[row.topic] = Series(
                        db, len(groups), row, row.topic in targets
                    )
                group.append(row)
                active[row.topic] = group
                if pos % 1024 == 0:
                    for group in active.values():
                        group.flush()
                    active.clear()
            for group in active.values():
                group.flush()
            db.commit()
            yield groups
    except sqlite3.Error as exc:
        raise ValueError(f"temporary telemetry index: {exc}") from exc
