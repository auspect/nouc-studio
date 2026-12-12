"""Versioned browser acceptance tests (element-level overflow + live Marimo reactivity).

Skipped cleanly in environments without Playwright installed (such as default core
installs without the `[browser]` extra); runs automatically when Playwright is available.
"""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path

import pytest

from nouc_studio.config import NoucConfig
from nouc_studio.pipeline.runner import AnalysisPipeline
from nouc_studio.verification.browser import (
    BrowserScenarioStep,
    find_browser_executable,
    inspect_page_overflow,
    run_browser_check,
)

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not HAS_PLAYWRIGHT, reason="Playwright not installed (install nouc-studio[browser]).")
def test_element_overflow_detector_fails_on_clipped_nowrap_cards_at_1280(tmp_path: Path) -> None:
    """Negative test: element-level overflow MUST catch clipped flex cards even when scrollWidth == innerWidth."""
    sync_playwright = importlib.import_module("playwright.sync_api").sync_playwright

    broken_html = tmp_path / "clipped_cards.html"
    broken_html.write_text(
        """<!doctype html>
<html style="overflow-x:hidden;"><body style="margin:0;overflow-x:hidden;">
  <div style="overflow-x:hidden;width:100%;">
    <div style="display:flex;flex-wrap:nowrap;gap:16px;padding:16px;width:100%;box-sizing:border-box;">
      <div style="min-width:360px;border:1px solid #ccc;padding:16px;">Card 1: Total Records</div>
      <div style="min-width:360px;border:1px solid #ccc;padding:16px;">Card 2: Total Revenue</div>
      <div style="min-width:360px;border:1px solid #ccc;padding:16px;">Card 3: Mean Revenue</div>
      <div style="min-width:360px;border:1px solid #ccc;padding:16px;">Card 4: Total Operating Cost (clipped!)</div>
    </div>
  </div>
</body></html>""",
        encoding="utf-8",
    )

    exe = find_browser_executable()
    launch_kwargs = {"headless": True, "args": ["--disable-gpu", "--no-first-run", "--no-proxy-server"]}
    if exe:
        launch_kwargs["executable_path"] = exe

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kwargs)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(broken_html.as_uri(), wait_until="load")
            # Prove page-level scrollWidth alone misses this clipped card bug
            assert page.evaluate("document.documentElement.scrollWidth") == 1280
            issues = inspect_page_overflow(page, viewport_label="1280x800", context="broken_nowrap")
            assert len(issues) >= 1
            assert any("Card 4" in issue.text or issue.right > 1280 for issue in issues)
        finally:
            browser.close()


@pytest.mark.skipif(not HAS_PLAYWRIGHT, reason="Playwright not installed (install nouc-studio[browser]).")
def test_run_browser_check_fails_on_intentionally_clipped_marimo_app(tmp_path: Path) -> None:
    """Negative end-to-end test: `run_browser_check` fails on a Marimo app with clipped nowrap stat cards."""
    broken_nb = tmp_path / "broken_cards.py"
    broken_nb.write_text(
        """import marimo

app = marimo.App(width="full")

with app.setup:
    import marimo as mo


@app.cell
def clipped_view():
    cards = [
        mo.stat(
            label=f"Very Long Analytical Metric Heading Number {i}",
            value="999,999,999.00",
            caption="Grade A · Range: [900,000,000, 1,100,000,000] · quarterly_financials_source.csv",
            bordered=True,
        )
        for i in range(1, 5)
    ]
    mo.hstack(cards, widths="equal", wrap=False, gap=1.0)
    return


if __name__ == "__main__":
    app.run()
""",
        encoding="utf-8",
    )
    report = run_browser_check(
        broken_nb,
        viewports=((1280, 800),),
        scenario=[
            BrowserScenarioStep(action="expect_text", target="999,999,999.00"),
            BrowserScenarioStep(action="check_overflow", target="clipped_stat_row"),
        ],
    )
    assert report.passed is False
    assert len(report.overflow_issues) >= 1
    assert any(issue.right > 1280 for issue in report.overflow_issues)


@pytest.mark.skipif(not HAS_PLAYWRIGHT, reason="Playwright not installed (install nouc-studio[browser]).")
def test_nouc_check_browser_passes_on_generated_app_and_offline_html(tmp_path: Path) -> None:
    """Positive test: fixed 3-card wrapping layout + tab persistence + SQL hardening pass at 1440x900 & 1280x800."""
    out_dir = tmp_path / "browser_walkthrough"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=ROOT, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Verify desktop layout, scenario reactivity, lineage, and SQL explorer.",
        input_paths=[ROOT / "examples" / "sample_bundle" / "quarterly_financials.csv"],
        output_dir=out_dir,
        app_title="Browser Gate Walkthrough",
        export_recording=True,
        render_offline_html=True,
    )
    assert report.all_passed
    assert report.recording_report is not None
    assert report.recording_report.offline_html_path is not None

    browser_report = run_browser_check(
        Path(report.notebook_bundle.notebook_path),
        viewports=((1440, 900), (1280, 800)),
        offline_html=Path(report.recording_report.offline_html_path),
        expected_baseline_text="691,900",
        expected_shocked_text="761,090",
        expected_invariant_text="6 rows",
    )
    assert browser_report.passed, browser_report.model_dump_json(indent=2)
    assert browser_report.console_errors == []
    assert browser_report.page_errors == []
    assert browser_report.overflow_issues == []
    assert browser_report.offline_external_requests == []
    assert browser_report.viewports_checked == ["1440x900", "1280x800"]
