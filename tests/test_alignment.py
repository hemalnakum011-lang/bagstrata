from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bagstrata import Sample
from bagstrata.alignment import align, fit_clock

EPOCH = 1700000000000000000


def row(t: int) -> Sample:
    return Sample("x", EPOCH + t, EPOCH + t, values={"x": float(t), "mode": 1})


@pytest.mark.parametrize(
    ("method", "t", "expected"),
    [
        ("nearest", 0, (0,)),
        ("nearest", 5, (0,)),
        ("nearest", 6, (10,)),
        ("nearest", 11, (10,)),
        ("previous", -1, ()),
        ("previous", 0, (0,)),
        ("previous", 9, (0,)),
        ("previous", 11, (10,)),
        ("next", -1, (0,)),
        ("next", 0, (0,)),
        ("next", 1, (10,)),
        ("next", 11, ()),
        ("linear", -1, ()),
        ("linear", 0, (0,)),
        ("linear", 3, (0, 10)),
        ("linear", 11, ()),
    ],
)
def test_edges(method, t, expected):
    result = align([row(t)], [row(10), row(0)], method=method, tolerance_ns=10, fields=["x"])
    match = result.matches[0]
    assert match.target_ns == tuple(EPOCH + x for x in expected)
    assert result.coverage == float(bool(expected))
    if method == "linear" and expected:
        assert match.values == {"x": pytest.approx(t)}
    assert result.confidence == "insufficient"


@given(
    st.lists(st.integers(-10000, 10000), min_size=1, max_size=40), st.integers(-12000, 12000)
)
def test_nearest_matches_exhaustive(times, t):
    result = align([row(t)], map(row, times), tolerance_ns=30000)
    best = min(times, key=lambda x: (abs(t - x), x))
    assert result.matches[0].target_ns == (EPOCH + best,)
    assert result.max_ns == abs(best - t)


@pytest.mark.parametrize("method", ["nearest", "previous", "next", "linear"])
def test_tolerance_inclusive(method):
    opts = dict(method=method, fields=["x"])
    for budget in (4, 5):
        res = align([row(5)], [row(0), row(10)], tolerance_ns=budget, **opts)
        assert res.coverage == (budget == 5)


@pytest.mark.parametrize(
    "pairs",
    [
        [],
        [(0, 0)],
        [(0, 0), (1, 1)],
        [(0, 0), (0, 1), (1, 2)],
        [(0, 0), (1, 1), (2, -1)],
        [(0, 0), (1, 1), (2, True)],
        [(0, 0), (1, 1), (2,)],
    ],
)
def test_bad_anchors(pairs):
    with pytest.raises(ValueError):
        fit_clock(pairs)


@pytest.mark.parametrize("ppm", [-1001, -1, 0, 1, 782])
def test_fit_epoch_precision(ppm):
    clock = fit_clock(
        [(EPOCH + i * 1000000, EPOCH + 7 + i * (1000000 + ppm)) for i in range(4)]
    )
    assert clock.offset_ns == 7 and clock.drift_ppm == ppm
    assert clock.rms_ns == clock.max_residual_ns == 0
    assert clock.convert(EPOCH + 5000000) == EPOCH + 7 + 5 * (1000000 + ppm)


def test_mixed_domains():
    targets = [Sample("y", i, 100 + i) for i in range(4)]
    sources = [Sample("x", i, 1000 + i) for i in range(4)]
    clock = fit_clock([(i, 1000 + i) for i in range(3)])
    result = align(sources, targets, tolerance_ns=0, target_domain="record", clock=clock)
    assert result.coverage == 1 and result.rms_ns == 0
    assert result.confidence == "uncertain"
    assert (
        align(
            sources[:3], targets, tolerance_ns=0, target_domain="record", clock=clock
        ).confidence
        == "complete"
    )


def test_incomplete_observations():
    rows = [row(i) for i in range(5)] + [Sample("y", 0)]
    result = align(rows, rows, tolerance_ns=0)
    assert result.missing_targets == 1 and result.coverage == 5 / 6
    assert result.confidence == "partial"
    assert result.matches[-1].source_ns is None
    assert align(rows, rows, tolerance_ns=10, method="linear", fields=["x", "z"]).coverage == 0


@pytest.mark.parametrize(
    "options",
    [
        {"method": "linear"},
        {"method": "bad"},
        {"source_domain": "record"},
        {"source_domain": "bad"},
        {"tolerance_ns": True},
        {"tolerance_ns": -1},
        {"tolerance_ns": 2.3},
    ],
)
def test_invalid_options(options):
    with pytest.raises(ValueError):
        align([], [], **{"tolerance_ns": 2, **options})


def test_missing_stream():
    result = align([row(0)], [], tolerance_ns=0)
    assert result.rms_ns is result.max_ns is None
    assert result.coverage == 0


def test_bad_fit_reduces_confidence():
    clock = fit_clock([(0, 0), (10, 8), (20, 22)])
    targets = [Sample("y", i, i) for i in (0, 10, 20)]
    sources = [Sample("x", i, clock.convert(i)) for i in (0, 10, 20)]
    assert clock.max_residual_ns > 0
    assert align(sources, targets, tolerance_ns=0, clock=clock).confidence == "uncertain"


@pytest.mark.parametrize("domain", ["record", "stamp"])
def test_extrapolation_uses_raw_clock_before_rounding(domain):
    clock = fit_clock([(0, 0), (2, 1), (4, 2)])
    sources = [Sample("s", i, i) for i in range(3)]
    targets = [Sample("t", i, i) for i in (-1, 2, 4)]
    report = align(sources, targets, target_domain=domain, tolerance_ns=0, clock=clock)
    assert report.rms_ns == 0
    assert report.confidence == "uncertain"
