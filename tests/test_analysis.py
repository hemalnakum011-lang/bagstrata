from __future__ import annotations

import json
from collections.abc import Iterator

import pytest

from bagstrata import Detector, Finding, Limit, Pair, Profile, Sample, Trace, analyze, compare
from bagstrata.model import MS


def samples(topic: str, *times: int) -> list[Sample]:
    return [Sample(topic, n * MS, (n - 1) * MS, 8) for n in times]


def test_statistics_and_precision() -> None:
    base = 1700000000000000000
    report = analyze([Sample("a", base + i, base + i - 2, 8) for i in range(5)])
    assert report.start_ns == base and report.end_ns == base + 4
    assert report.topics["a"] == {
        "kind": "",
        "count": 5,
        "bytes": 40,
        "first_ns": base,
        "last_ns": base + 4,
        "rate_hz": 1e9,
        "nominal_hz": 1e9,
        "p95_gap_ms": 1e-6,
        "max_gap_ms": 1e-6,
        "stamped": 5,
        "p95_abs_age_ms": 2e-6,
    }
    assert json.loads(json.dumps(report.to_dict()))["schema"] == 1


def test_inferred_cadence_excludes_nonpositive_steps() -> None:
    report = analyze(samples("a", 0, 1, 1, 2, 3, 4, 7, 11), checks=["gaps"])
    assert report.topics["a"]["nominal_hz"] == 1000
    assert [(f.code, f.start_ns, f.end_ns) for f in report.findings] == [
        ("gap", 7 * MS, 11 * MS)
    ]
    assert not report.failed() and report.failed("warning")
    assert not analyze(samples("a", 0, 1, 2, 100), checks=["gaps"]).findings


def test_explicit_hz_on_sparse_trace() -> None:
    report = analyze(samples("a", 0, 50), Profile({"a": Limit(hz=100)}), checks=["gaps"])
    assert "about 4 missing" in report.findings[0].detail
    assert not report.failed()


def test_intersections_split_when_active_set_changes() -> None:
    streams = (
        samples("a", 0, 10) + samples("b", 2, 8) + samples("c", 5, 11) + samples("d", 11, 13)
    )
    config = Profile({k: Limit(max_gap_ms=1) for k in "abcd"})
    report = analyze(streams, config, checks=["gaps"])
    shared = [
        (f.topics, f.start_ns // MS, f.end_ns // MS)
        for f in report.findings
        if f.code == "shared_gap"
    ]
    assert shared == [(("a", "b"), 2, 5), (("a", "b", "c"), 5, 8), (("a", "c"), 8, 10)]
    assert report.failed() and not report.failed("never")
    assert len([f for f in report.findings if f.level == "error"]) == 4


def test_age_groups_signed_offsets_boundary_and_eof() -> None:
    rows = [Sample("a", i * MS, (i - age) * MS) for i, age in enumerate((5, -6, 8, 5, 9))]
    report = analyze(rows, Profile({"a": Limit(max_age_ms=5)}), checks=["age"])
    assert [(f.start_ns, f.end_ns) for f in report.findings] == [(MS, 2 * MS), (4 * MS, 4 * MS)]
    assert "+8.000" in report.findings[0].detail
    assert report.findings[1].detail.startswith("1 outside")


def test_missing_and_corrupt_headers() -> None:
    report = analyze(
        [Sample("a", 1, error="bad")], Profile({"a": Limit(max_age_ms=1), "b": Limit()})
    )
    assert {f.code for f in report.findings} >= {"decode", "age_unavailable", "missing_topic"}
    assert report.failed()
    assert report.topics["a"]["rate_hz"] is None


def test_file_order_and_missing_header_reset() -> None:
    report = analyze(
        [
            Sample("a", 10, 8),
            Sample("a", 9, 8),
            Sample("a", 11, 2),
            Sample("a", 15),
            Sample("a", 16, 1),
        ],
        checks=["clocks"],
    )
    assert [(f.code, f.start_ns, f.end_ns) for f in report.findings] == [
        ("record_rewind", 9, 10),
        ("stamp_repeat", 9, 10),
        ("stamp_rewind", 9, 11),
    ]


def test_sync_direction_reuse_and_endpoints() -> None:
    profile = Profile(sync=(Pair("a", "b", 2),))
    result = analyze(samples("a", 0, 1, 4, 20) + samples("b", 10, 2), profile, checks=[])
    assert result.sync == [
        {"source": "a", "target": "b", "matched": 4, "outside": 1, "max_ms": 10, "p95_ms": 10}
    ]
    assert result.findings == [
        Finding(
            "sync_skew",
            ("a", "b"),
            20 * MS,
            20 * MS,
            "1/4 over 2 ms (worst 10.000 ms)",
            "error",
        )
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [Sample("a", 0)],
        [Sample("b", 0, 0)],
        [Sample("a", 1, 1), Sample("b", 0), Sample("b", 1, 1)],
    ],
)
def test_incomplete_sync_fails_closed(rows: list[Sample]) -> None:
    report = analyze(rows, Profile(sync=(Pair("a", "b", 1),)))
    assert "sync_unavailable" in {f.code for f in report.findings}
    assert report.failed()


def test_comparison_and_isolation() -> None:
    before = analyze(samples("a", 0, 10) + samples("b", 0), checks=["gaps"])
    after = analyze(samples("a", 100, 120) + samples("c", 0), checks=["gaps"])
    assert compare(before, after) == {
        "added": ["c"],
        "removed": ["b"],
        "finding_delta": {},
        "delta": {"a": {"max_gap_ms": 10, "rate_hz": -50, "p95_abs_age_ms": 0}},
    }
    assert before.topics["a"]["max_gap_ms"] == 10


def test_custom_detector() -> None:
    def run(trace: Trace) -> Iterator[Finding]:
        yield trace.issue("test", 9, 3, trace.topic)

    registry = {"local": Detector("custom", run)}
    result = analyze(samples("b", 1) + samples("a", 2), registry=registry)
    assert result.checks == ("local",)
    assert result.findings == [Finding("test", (name,), 3, 9, name) for name in "ab"]


@pytest.mark.parametrize("checks", [["bad"], ["age", "age"], ["clocks"], []])
def test_invalid_selection(checks: list[str]) -> None:
    with pytest.raises(ValueError):
        analyze(samples("a", 0), Profile({"a": Limit(max_gap_ms=2)}), checks=checks)


def test_required_detector() -> None:
    with pytest.raises(ValueError, match="requires age"):
        analyze(samples("a", 0), Profile({"a": Limit(max_age_ms=1)}), checks=["gaps"])


def test_invalid_data() -> None:
    with pytest.raises(ValueError, match="no messages"):
        analyze([])
    with pytest.raises(ValueError, match="conflicting"):
        analyze([Sample("a", 1), Sample("a", 2, kind="other")])


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"unknown": {}},
        {"topics": []},
        {"topics": {"": {}}},
        {"topics": {"a": {"hz": True}}},
        {"topics": {"a": {"hz": 0}}},
        {"topics": {"a": {"hz": float("inf")}}},
        {"topics": {"a": {"age": 1}}},
        {"sync": {}},
        {"sync": [{}]},
        {"sync": [{"source": "a", "target": "a", "max_skew_ms": 1}]},
        {"sync": [{"source": "a", "target": "b", "max_skew_ms": 1}] * 2},
    ],
)
def test_invalid_profile(data: object) -> None:
    with pytest.raises(ValueError):
        Profile.parse(data)


def test_explicit_null_cannot_silently_disable_a_budget() -> None:
    with pytest.raises(ValueError, match="numeric limits"):
        Profile.parse({"topics": {"/imu": {"max_gap_ms": None}}})


def test_age_window_covers_internal_recorder_reversal() -> None:
    rows = [Sample("a", i * MS, 0) for i in (50, 90, 60)]
    report = analyze(rows, Profile({"a": Limit(max_age_ms=1)}), checks=["age"])
    (item,) = report.findings
    assert (item.start_ns, item.end_ns) == (50 * MS, 90 * MS)
    assert "+90.000" in item.detail


@pytest.mark.parametrize("delta", [249, 250])
def test_fractional_millisecond_limits(delta: int) -> None:
    budget = 0.000249
    profile = Profile(
        {"a": Limit(max_gap_ms=budget, max_age_ms=budget)},
        (Pair("a", "b", budget),),
    )
    rows = [Sample("a", 0, 0), Sample("a", delta, 0), Sample("b", 0, delta)]
    report = analyze(rows, profile, checks=["gaps", "age"])
    expected = set() if delta == 249 else {"gap", "age", "sync_skew"}
    assert {item.code for item in report.findings} == expected


def test_sync_window_includes_reordered_samples() -> None:
    rows = [Sample("a", t, t) for t in (50, 90, 60)] + [Sample("b", 0, 0)]
    profile = Profile(sync=(Pair("a", "b", 0.00001),))
    report = analyze(rows, profile, checks=[])
    (event,) = report.findings
    assert (event.start_ns, event.end_ns, report.sync[0]["outside"]) == (50, 90, 3)


@pytest.mark.parametrize("memory", [None, 1])
def test_period_equality(memory):
    profile = Profile({"t": Limit(hz=0.16384)})
    for d in (-1, 0, 1):
        rows = [Sample("t", 0), Sample("t", 18_310_546_875 + d)]
        assert analyze(rows, profile, memory_mb=memory).failed("warning") == (d > 0)
