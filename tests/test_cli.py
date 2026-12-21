from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from bagstrata import Sample, analyze, discover, read
from bagstrata.cli import main
from bagstrata.demo import PROFILE, demo
from bagstrata.render import html, text


def test_entry_points() -> None:
    for cmd in ([sys.executable, "-m", "bagstrata", "checks"], ["bagstrata", "checks"]):
        result = subprocess.run(cmd, text=True, capture_output=True, check=True)
        for name, plugin in discover().items():
            assert f"{name}: {plugin.summary}" in result.stdout
        assert {"clocks", "age", "gaps"} <= discover().keys()
        assert not result.stderr


def test_demo_workflow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bag = str(tmp_path / "flight.db3")
    config = tmp_path / "limits.json"
    page = tmp_path / "index.html"
    assert main(["demo", bag]) == 0
    config.write_text(capsys.readouterr().out)
    assert json.loads(config.read_text()) == PROFILE
    options = [
        "--profile",
        str(config),
        "--check",
        "gaps",
        "--check",
        "age",
        "--check",
        "clocks",
    ]
    assert main(["analyze", bag, *options, "--json", "--html", str(page)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert Counter(e["code"] for e in result["findings"]) == {
        "gap": 2,
        "age": 2,
        "stamp_rewind": 2,
        "shared_gap": 1,
        "sync_skew": 1,
    }
    shared = next(e for e in result["findings"] if e["code"] == "shared_gap")
    assert shared["end_ns"] - shared["start_ns"] == 550_000_000
    assert "550.000 ms" in page.read_text(encoding="utf-8")
    assert main(["analyze", bag, *options, "--fail-on", "never"]) == 0
    assert "8 findings" in capsys.readouterr().out
    baseline = tmp_path / "clean.db3"
    demo(baseline, clean=True)
    assert main(["analyze", str(baseline), *options, "--fail-on", "warning"]) == 0
    assert "0 findings" in capsys.readouterr().out
    assert main(["compare", str(baseline), bag, *options]) == 0
    diff = json.loads(capsys.readouterr().out)
    assert diff["delta"]["/imu"]["max_gap_ms"] == 600
    assert diff["finding_delta"]["gap"] == 2


def test_export_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "record.db3"
    demo(source)
    out = tmp_path / "samples.jsonl"
    assert main(["export", str(source)]) == 0
    out.write_text(capsys.readouterr().out, encoding="utf-8")
    assert list(read(source)) == list(read(out))


@pytest.mark.parametrize("bad", ["{}", '{"topic":"foo","time_ns":0}\ninvalid', ""])
def test_input_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    p = tmp_path / "input.jsonl"
    p.write_text(bad)
    assert main(["analyze", str(p), "--json"]) == 2
    streams = capsys.readouterr()
    assert "bagstrata:" in streams.err and not streams.out


def test_refuse_overwrite_and_malformed_profile(tmp_path: Path) -> None:
    path = tmp_path / "samples.jsonl"
    path.write_text('{"topic":"a","time_ns":0}')
    config = tmp_path / "p.json"
    config.write_text('{"topics":{},"topics":{}}')
    assert main(["analyze", str(path), "--profile", str(config)]) == 2
    assert main(["analyze", str(path), "--html", str(path)]) == 2
    assert list(read(path)) == [Sample("a", 0)]


def test_html_is_offline_and_escapes_topic() -> None:
    topic = "</script><script>alert('x')</script>"
    page = html(analyze([Sample(topic, 0)]))
    assert topic not in page and "/*REPORT_DATA*/" not in page
    assert r"\u003c/script>" in page and page.count("</script>") == 2
    assert "http://" not in page and "https://" not in page


def test_truncation_only_affects_terminal() -> None:
    report = analyze([Sample("a", i, 0) for i in range(55)], checks=["clocks"])
    assert "Showing first 50" in text(report)
    assert len(report.to_dict()["findings"]) == 54
