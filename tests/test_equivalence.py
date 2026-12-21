"""Storage contract tests through public APIs and the detector boundary."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bagstrata import Detector, Finding, Sample, Trace, analyze, checks, discover, read


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["a", "b", "c"]),
            st.integers(-8, 8),
            st.one_of(st.none(), st.integers(-(2**63), 2**64 - 1)),
            st.text(max_size=10),
            st.floats(allow_nan=False, allow_infinity=False),
        ),
        min_size=1,
        max_size=40,
    )
)
@settings(max_examples=40, deadline=None)
def test_filtered_plugin_trace_roundtrip(
    records: list[tuple[str, int, int | None, str, float]],
) -> None:
    rows = [
        Sample(topic, t, stamp, i, "test", frame, {"value": value})
        for i, (topic, t, stamp, frame, value) in enumerate(records)
    ]
    accepted = [row for row in rows if row.topic != "b" and -5 <= row.time_ns <= 6]

    def inspect(trace: Trace) -> Iterator[Finding]:
        expected = tuple(row for row in accepted if row.topic == trace.topic)
        assert tuple(trace.samples) == expected
        assert trace.samples[-1] == expected[-1]
        assert tuple(trace.samples[:2]) == expected[:2]
        assert tuple(reversed(trace.samples)) == expected[::-1]
        yield trace.issue("test", expected[0].time_ns, expected[-1].time_ns, repr(expected))

    registry = {"inspect": Detector("trace inspection", inspect)}
    if not accepted:
        with pytest.raises(ValueError, match="no messages"):
            analyze(
                iter(rows),
                memory_mb=1,
                registry=registry,
                topics=["a", "c"],
                start_ns=-5,
                end_ns=6,
            )
        return
    expected = analyze(accepted, registry=registry)
    assert (
        analyze(
            iter(rows), memory_mb=1, registry=registry, topics=["a", "c"], start_ns=-5, end_ns=6
        )
        == expected
    )


@pytest.mark.parametrize(
    "body",
    [
        "SUMMARY = 'missing run'",
        "def run(trace): return []",
        "SUMMARY = '  '\ndef run(trace): return []",
        "SUMMARY = 'invalid'\nrun = 42",
        "SUMMARY = 'integration'\ndef run(trace): return []",
    ],
)
def test_module_discovery_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    (tmp_path / "external_test.py").write_text(body, encoding="utf-8")
    (tmp_path / "_ignored.py").write_text("raise AssertionError", encoding="utf-8")
    monkeypatch.setattr(checks, "__path__", [str(tmp_path)])
    try:
        if "integration" in body:
            assert list(discover()) == ["external_test"]
            assert analyze([Sample("a", 0)], memory_mb=1).checks == ("external_test",)
        else:
            with pytest.raises(TypeError, match="external_test"):
                discover()
    finally:
        sys.modules.pop("bagstrata.checks.external_test", None)
        if hasattr(checks, "external_test"):
            delattr(checks, "external_test")


@pytest.mark.parametrize(
    "bad",
    [
        '{"topic":"a","time_ns":true}',
        '{"topic":"a","time_ns":0,"time_ns":1}',
        '{"topic":',
        '{"topic":"a","time_ns":1,"values":{"x":NaN}}',
    ],
)
def test_malformed_input_after_chunk_flush(tmp_path: Path, bad: str) -> None:
    source = tmp_path / "bad.jsonl"
    source.write_text('{"topic":"a","time_ns":0}\n' * 1024 + bad, encoding="utf-8")
    with pytest.raises(ValueError, match="1025"):
        analyze(read(source), memory_mb=1, temp_dir=str(tmp_path))
    assert list(tmp_path.iterdir()) == [source]


def test_plugin_exception_releases_index(tmp_path: Path) -> None:
    def fail(trace: Trace) -> Iterator[Finding]:
        for sample in trace.samples:
            yield trace.issue("test", sample.time_ns, sample.time_ns, "")
            raise RuntimeError("plugin failure")

    with pytest.raises(RuntimeError, match="plugin failure"):
        analyze(
            (Sample("a", i) for i in range(2049)),
            memory_mb=1,
            temp_dir=str(tmp_path),
            registry={"fail": Detector("test", fail)},
        )
    assert not list(tmp_path.iterdir())


def test_large_stream_exact_rank_after_multiple_flushes(tmp_path: Path) -> None:
    def rows() -> Iterator[Sample]:
        t = 2**63
        yield Sample("a", t, t)
        for step in range(1, 100001):
            t += step
            yield Sample("a", t, t - step)

    result = analyze(rows(), memory_mb=1, temp_dir=str(tmp_path))
    topic = result.topics["a"]
    assert topic["count"] == 100001
    assert topic["p95_gap_ms"] == 0.095
    assert topic["p95_abs_age_ms"] == 0.095
    assert topic["nominal_hz"] == 1e9 / 50000.5
    assert result.end_ns == 2**63 + 5000050000
    assert [f.code for f in result.findings] == ["stamp_repeat"]
    assert not list(tmp_path.iterdir())
