from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from bagstrata import Profile, Sample, analyze, read
from bagstrata.demo import PROFILE, demo
from bagstrata.render import _plots, html


def test_preserve_spikes_and_bounds() -> None:
    rows = [
        Sample("/imu", i, i - 8, values={"x": {-1: 1, 500: 13, 501: -14}.get(i, 2)})
        for i in range(5000)
    ]
    data = _plots(analyze(rows), rows)
    assert sum(data["hist"]["/imu"]) == 4999
    offset, signal = data["plots"]
    assert len(signal[2]) <= 1200
    assert {v for _, v in signal[2]} == {2, 13, -14}
    assert {v for _, v in offset[2]} == {8e-6}


def test_cap_and_escape_field_names() -> None:
    rows = [Sample("constructor", 1, values={f"</script>{i}": i for i in range(80)})]
    report = analyze(rows)
    data = _plots(report, rows)
    assert len(data["plots"]) == 64 and data["limited"]
    assert html(report, rows).count("</script>") == 2


def test_no_negative_intervals_in_distribution() -> None:
    rows = [Sample("a", t) for t in (1, 1, 0, 2, 6, 13)]
    assert _plots(analyze(rows), rows)["hist"]["a"][:4] == [0, 1, 2, 0]


def test_plot_span_guard() -> None:
    with pytest.raises(ValueError, match="outside"):
        html(analyze([Sample("a", 0)]), [Sample("a", 1)])


@pytest.mark.skipif(not os.environ.get("BROWSER_TEST"), reason="opt-in local Chromium")
def test_browser(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    path = tmp_path / "demo.db3"
    demo(path)
    page_path = tmp_path / "report.html"
    report = analyze(read(path), Profile.parse(PROFILE))
    page_path.write_text(html(report, read(path)), encoding="utf8")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page(viewport={"width": 1360, "height": 990})
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(page_path.as_uri())
        assert page.locator("#events tr").count() == 8
        if os.environ.get("DASHBOARD_CAPTURE"):
            page.screenshot(path="docs/dashboard.png")
        page.select_option("#incident", index=1)
        page.keyboard.press("0")
        page.click("#theme")
        page.select_option("#kind", index=1)
        page.select_option("#signal", index=1)
        page.hover("#wave")
        page.click("#headers button:nth-child(1)", strict=False)
        page.fill("#query", "shared_gap")
        assert page.locator("#events tr").count() == 1
        with page.expect_download() as capture:
            page.click("#export")
        assert json.loads(capture.value.path().read_text())[0]["start_ns"] == str(
            report.start_ns + 5050000000
        )
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        if os.environ.get("DASHBOARD_CAPTURE"):
            page.screenshot(path="build/mobile.png")
        assert not errors
        browser.close()
