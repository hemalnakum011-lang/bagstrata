from __future__ import annotations

import os
from pathlib import Path

import pytest

from bagstrata import Profile, Sample, analyze, read
from bagstrata.demo import PROFILE, demo
from bagstrata.regression import comparison_html, distribution, history


@pytest.mark.skipif(not os.environ.get("BROWSER_TEST"), reason="opt-in local Chromium")
def test_comparison_browser(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    path = tmp_path / "comparison.html"
    runs = {}
    histograms = {}
    for name, clean in [("baseline.db3", True), ("flight.db3", False), ("retest.db3", True)]:
        recording = tmp_path / name
        demo(recording, clean=clean)
        runs[name] = analyze(read(recording), Profile.parse(PROFILE))
        histograms[name] = distribution(read(recording))
    result = history(
        runs.pop("baseline.db3"),
        runs.items(),
        baseline_name="baseline.db3",
        thresholds={"max_gap_ms": 20},
        histograms=histograms,
    )
    path.write_text(comparison_html(result), encoding="utf8")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page(viewport={"width": 1120, "height": 670})
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(path.as_uri())
        page.select_option("#metric", "max_gap_ms")
        grid = page.locator("#grid")
        assert "Regression" in grid.inner_text() and "Passed" in grid.inner_text()
        assert "Δ 600" in grid.inner_text()
        if os.environ.get("DASHBOARD_CAPTURE"):
            page.screenshot(path="docs/comparison.png")
        page.fill("#filter", "/imu")
        assert page.locator("#grid tr").count() == 2
        page.select_option("#metric", "gap_tv")
        assert "Δ" not in grid.inner_text()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.body.scrollWidth<=innerWidth")

        attack = "</script><img src=x onerror='window.injected=1'>"
        report = analyze([Sample(attack, 0), Sample("__proto__", 1)])
        hostile = history(report, [(attack, report)], baseline_name=attack)
        path.write_text(comparison_html(hostile), encoding="utf8")
        page.reload()
        assert grid.inner_text().count(attack) == 3
        assert "__proto__" in grid.inner_text()
        assert not page.locator("img").count() and not page.evaluate("window.injected")
        assert not errors
        browser.close()
