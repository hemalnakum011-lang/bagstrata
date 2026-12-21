from __future__ import annotations

import random
from pathlib import Path

import pytest

from bagstrata import Limit, Pair, Profile, Sample, analyze
from bagstrata.storage import indexed, select_samples


@pytest.mark.parametrize("seed", range(8))
def test_randomized_equivalence(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    rows = []
    for i in range(1200):
        time = 2**63 + i + rng.randrange(-4, 5)
        stamp = time - rng.randrange(-10, 11) if seed % 2 or i % 5 else None
        rows.append(
            Sample(
                rng.choice("abc"),
                time,
                stamp,
                size=i,
                values={"x": 1.4},
                error="bad" if i % 111 == 0 else "",
            )
        )
    config = Profile(
        {"a": Limit(max_age_ms=0.000005), "b": Limit(hz=200000000), "x": Limit()},
        (Pair("a", "b", 0.000001), Pair("b", "c", 0.000005), Pair("c", "x", 1)),
    )
    assert analyze(iter(rows), config, memory_mb=1, temp_dir=str(tmp_path)) == analyze(
        rows, config
    )
    assert not list(tmp_path.iterdir())


def test_extreme_timestamps() -> None:
    lo, hi = -(2**63), 2**64 - 1
    rows = [Sample("a", lo, hi), Sample("a", hi, lo), Sample("b", hi, lo)]
    profile = Profile(sync=(Pair("a", "b", 1),))
    assert analyze(rows, profile, memory_mb=1) == analyze(rows, profile)


def test_random_access_and_slicing() -> None:
    rows = [Sample("a", i, frame="f", values={"x": i}) for i in range(1030)]
    with indexed(rows, 1, None, set()) as groups:
        s = groups["a"]
        assert s[-1] == rows[-1]
        assert s[1020:1027] == tuple(rows[1020:1027])
        assert s[::-101] == tuple(rows[::-101])
        with pytest.raises(IndexError):
            _ = s[len(s)]


@pytest.mark.parametrize("budget", [True, 0, -1, 1048577, 1.5])
def test_bad_budget(budget) -> None:
    with pytest.raises(ValueError, match="memory_mb"):
        analyze([], memory_mb=budget)


def test_filter_and_progress() -> None:
    rows = [Sample("a" if i % 2 else "b", i) for i in range(10001)]
    calls: list[int] = []
    assert list(
        select_samples(rows, topics=["a"], start_ns=3, end_ns=5, progress=calls.append)
    ) == [rows[3], rows[5]]
    assert calls == [10000, 10001]
    with pytest.raises(ValueError, match="start_ns"):
        analyze(rows, start_ns=5, end_ns=4, memory_mb=1)


def test_cleanup_after_interrupt(tmp_path: Path) -> None:
    def stop(n: int) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        analyze(
            (Sample("a", i) for i in range(12000)),
            progress=stop,
            temp_dir=str(tmp_path),
            memory_mb=1,
        )
    assert not list(tmp_path.iterdir())


def test_conflicting_types(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="conflicting"):
        analyze(
            [Sample("a", 0), Sample("a", 1, kind="new")], memory_mb=1, temp_dir=str(tmp_path)
        )
    assert not list(tmp_path.iterdir())


def test_many_sync_distances() -> None:
    rows = [Sample("a", i, i) for i in range(3000)] + [Sample("b", 0, 0)]
    config = Profile(sync=(Pair("a", "b", 0.0002),))
    assert analyze(rows, config, memory_mb=1) == analyze(rows, config)
