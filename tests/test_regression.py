from __future__ import annotations

import json

import pytest

from bagstrata import Sample, analyze
from bagstrata.cli import main
from bagstrata.regression import comparison_html, distribution, history


def run(period: int, name: str = "a", age: int = 10):
    return analyze(Sample(name, i * period, i * period - age) for i in range(6))


@pytest.mark.parametrize(
    ("key", "limit", "passed"),
    [
        ("rate_hz", 500, True),
        ("rate_hz", 499.99, False),
        ("rate_hz_pct", 50, True),
        ("rate_hz_pct", 49.9, False),
        ("max_gap_ms", 1, True),
        ("max_gap_ms", 0.99, False),
        ("max_gap_ms_pct", 100, True),
        ("max_gap_ms_pct", 90, False),
        ("p95_gap_ms", 1, True),
        ("p95_gap_ms", 0, False),
        ("p95_abs_age_ms", 0.00001, True),
        ("p95_abs_age_ms", 0, False),
        ("p95_abs_age_ms_pct", 100, True),
        ("p95_abs_age_ms_pct", 95, False),
    ],
)
def test_limits(key, limit, passed):
    baseline = run(1000000)
    result = history(
        baseline,
        [("test", run(2000000, age=20)), ("better", run(500000, age=5))],
        thresholds={key: limit},
    )
    assert result["passed"] is passed
    assert result["runs"][1]["passed"]
    assert result["runs"][0]["topics"]["a"]["rate_hz"]["percent"] == -50


def test_decimal_equality():
    result = history(run(300000), [("test", run(400000))], thresholds={"max_gap_ms": 0.1})
    assert result["passed"]


@pytest.mark.parametrize(
    "bad",
    [
        {"rate_hz": True},
        {"rate_hz": float("inf")},
        {"max_gap_ms": -1},
        {"gap_tv": 0.5},
        {"rate_hz": "100"},
        {"gap": 1},
        {"rate_hz": float("nan")},
    ],
)
def test_bad_limits(bad):
    with pytest.raises(ValueError):
        history(run(1), [("b", run(1))], thresholds=bad)


def test_changes_and_missing_data():
    result = history(
        run(1),
        [("removed", run(1, "b")), ("sparse", analyze([Sample("a", 0)]))],
        thresholds={"rate_hz_pct": 10},
    )
    change, sparse = result["runs"]
    assert change["added"] == ["b"] and change["removed"] == ["a"]
    assert change["failures"] == [{"topic": "a", "reason": "removed"}]
    assert sparse["failures"] == [{"topic": "a", "reason": "missing:rate_hz_pct"}]


def test_zero_baseline():
    data = history(run(1, age=0), [("test", run(1))], thresholds={"p95_abs_age_ms_pct": 100})
    assert not data["passed"]
    assert data["runs"][0]["topics"]["a"]["p95_abs_age_ms"]["percent"] is None


def test_histogram_extremes():
    times = [0, 0, 1, 3, 6, -(2**63), 2**64 - 1]
    bins = distribution(Sample("a", i) for i in times)["a"]
    assert bins[:3] == [1, 1, 2] and bins[65] == 1 and sum(bins) == 5


@pytest.mark.parametrize(("gap", "distance"), [(1, 0), (2, 1), (0, 1)])
def test_distribution_comparison(gap, distance):
    def hist(step):
        return distribution(Sample("a", step * i) for i in range(6))

    result = history(
        run(1),
        [("next", run(gap))],
        thresholds={"gap_tv": 0.5},
        histograms={"baseline": hist(1), "next": hist(gap)},
    )
    assert result["runs"][0]["topics"]["a"]["gap_tv"] == distance
    assert result["passed"] == (distance == 0)


def test_html_hostile_inputs():
    attack = "</script><img src=x onerror=alert(1)>"
    page = comparison_html(history(run(1, attack), [(attack, run(1, attack))]))
    assert attack not in page and page.count("</script>") == 2


def test_multi_cli(tmp_path, capsys):
    paths = []
    for gap in (1, 2, 1):
        p = tmp_path / f"p{len(paths)}.csv"
        p.write_text(f"time_ns,topic\n0,t\n{gap},t\n")
        paths.append(str(p))
    limits = tmp_path / "gate.json"
    limits.write_text('{"gap_tv":0.5}')
    page = tmp_path / "report.html"
    args = [
        "compare",
        *paths,
        "--html",
        str(page),
        "--thresholds",
        str(limits),
        "--memory-mb",
        "1",
    ]
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert [run["passed"] for run in result["runs"]] == [False, True]
    assert page.is_file()
    assert main(args) == 2
    assert main(["compare", *paths]) == 0
    assert json.loads(capsys.readouterr().out)["thresholds"] == {}
    limits.write_text("{}")
    assert main(["compare", *paths, "--thresholds", str(limits)]) == 2


def test_empty_history():
    with pytest.raises(ValueError):
        history(run(1), [])
