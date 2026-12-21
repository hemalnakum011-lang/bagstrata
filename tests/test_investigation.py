from __future__ import annotations

import argparse
import json
from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from bagstrata import Finding, Sample, analyze, read
from bagstrata.cli import _seconds, _write, main
from bagstrata.incidents import extract, incidents


def windows(bounds, gap=0):
    report = analyze([Sample("t", 0)])
    events = [Finding("test", (str(i % 2),), a, b, "") for i, (a, b) in enumerate(bounds)]
    return incidents(replace(report, findings=events), gap)


def test_chain():
    a, b = windows([(12, 16), (0, 10), (3, 4), (10, 11), (20, 20)], 1)
    assert a["indices"] == [1, 2, 3, 0] and a["earliest_index"] == 1
    assert a["topics"] == ["0", "1"] and a["duration_ns"] == 16
    assert [r["relation"] for r in a["relationships"]] == ["overlap", "touch", "near"]
    assert a["relationships"][0]["overlap_ns"] == 1
    assert a["relationships"][1]["common_topics"] == ["1"]
    assert b["id"] == 2 and b["duration_ns"] == 0


@given(
    st.lists(st.tuples(st.integers(-100, 100), st.integers(0, 30)), max_size=50),
    st.integers(0, 5),
)
def test_partition(rows, gap):
    result = windows([(a, a + span) for a, span in rows], gap)
    assert sorted(i for item in result for i in item["indices"]) == list(range(len(rows)))
    assert all(a["end_ns"] + gap < b["start_ns"] for a, b in zip(result, result[1:]))
    for item in result:
        assert len(item["relationships"]) == len(item["indices"]) - 1
        assert all(item["start_ns"] <= rows[i][0] <= item["end_ns"] for i in item["indices"])


@pytest.mark.parametrize("gap", [-1, True, 2.3])
def test_invalid_gap(gap):
    with pytest.raises(ValueError):
        windows([], gap)


def test_extract_reversals():
    rows = [Sample("a", i) for i in (0, 2, 5, 1)]
    assert list(extract(rows, 1, 2)) == [rows[1], rows[3]]
    with pytest.raises(ValueError):
        list(extract(rows, 2, 1))


@pytest.mark.parametrize(
    "value", ["nan", "inf", "-1", "0.0000000001", "1.0000000000000000000000000000001", "bad"]
)
def test_strict_seconds(value):
    with pytest.raises(argparse.ArgumentTypeError):
        _seconds(value)


@pytest.fixture
def trace(tmp_path):
    p = tmp_path / "trace.csv"
    p.write_text("topic,time_ns,stamp_ns,x\na,10,10,1\nb,11,11,2\na,12,9,3\nb,13,13,4\n")
    return str(p)


def test_incident_workflow(trace, tmp_path, capsys):
    assert main(["incidents", trace, "--memory-mb", "1", "--progress"]) == 0
    streams = capsys.readouterr()
    assert "4 rows" in streams.err
    result = json.loads(streams.out)
    assert result["incidents"][0]["duration_ns"] == 2
    out = tmp_path / "out.jsonl"
    cmd = [
        "investigate",
        trace,
        "--incident",
        "1",
        "--export",
        str(out),
        "--post",
        "0.000000001",
    ]
    assert main(cmd) == 0
    assert json.loads(capsys.readouterr().out)["window_ns"] == [10, 13]
    assert list(read(out)) == list(read(trace))
    assert main(cmd) == 2
    assert main(["investigate", trace, "--incident", "2"]) == 2


def test_no_export_into_input_directory(trace, tmp_path):
    out = tmp_path / "out.jsonl"
    assert main(["investigate", str(tmp_path), "--incident", "1", "--export", str(out)]) == 2
    assert not out.exists()


def test_cli_window(trace, capsys):
    assert main(["extract", trace, "--start", "1e-9", "--end", "2e-9", "--topic", "a"]) == 0
    assert json.loads(capsys.readouterr().out)["time_ns"] == 12
    assert main(["extract", trace, "--start", "1", "--end", "0"]) == 2


def test_cli_align(trace, capsys, tmp_path):
    cmd = ["align", trace, "--source", "a", "--target", "b", "--tolerance-ns", "2"]
    assert main(cmd) == 0
    assert json.loads(capsys.readouterr().out)["coverage"] == 1
    path = tmp_path / "anchors.json"
    path.write_text("[[10,10],[11,11],[12,12]]")
    assert main([*cmd, "--anchors", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["clock"]["drift_ppm"] == 0
    for bad in ("{}", "null", "[1,2,3]", "[[0],[1],[2]]"):
        path.write_text(bad)
        assert main([*cmd, "--anchors", str(path)]) == 2


def test_cleanup_after_failure(tmp_path):
    def interrupted():
        yield "partial"
        raise KeyboardInterrupt

    path = tmp_path / "partial"
    with pytest.raises(KeyboardInterrupt):
        _write(path, interrupted())
    assert not path.exists()


def test_cli_interrupt(trace, monkeypatch):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("bagstrata.cli.analyze", stop)
    assert main(["analyze", trace]) == 130
