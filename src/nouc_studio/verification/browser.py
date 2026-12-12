"""Versioned, zero-GPU desktop browser acceptance verifier for Marimo 0.26+ apps.

Implements element-by-element horizontal overflow checks across both light DOM and
open Shadow DOM roots (so clipped flex cards inside `overflow: hidden` containers
cannot hide behind `documentElement.scrollWidth == window.innerWidth`), notch-by-notch
slider interaction, tab-persistence verification, SQL explorer security checks, and
air-gapped `file://` offline HTML inspection.
"""

from __future__ import annotations

import importlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from nouc_studio.notebook.runner import marimo_server_command

DEFAULT_VIEWPORTS: tuple[tuple[int, int], ...] = ((1440, 900), (1280, 800))

# Traverses light DOM and all open Shadow DOM roots (Marimo web components).
# Flags any visible element whose bounding box extends past the viewport right edge
# unless it lives inside a genuinely scrollable inner container (overflow-x: auto/scroll)
# whose own bounding box fits inside the viewport.
CHECK_ELEMENT_OVERFLOW_JS = r"""(tolerancePx) => {
  const vw = window.innerWidth;
  const skipTags = new Set([
    'SCRIPT', 'STYLE', 'META', 'LINK', 'HEAD', 'TITLE', 'NOSCRIPT', 'BR',
    'PATH', 'G', 'DEFS', 'CLIPPATH', 'MARKER', 'TSPAN', 'LINEARGRADIENT', 'STOP'
  ]);
  const issues = [];

  function parentAcrossShadow(node) {
    if (!node) return null;
    if (node.parentElement) return node.parentElement;
    const root = node.getRootNode && node.getRootNode();
    return root && root.host ? root.host : null;
  }

  function insideFittingScrollContainer(el) {
    let cur = parentAcrossShadow(el);
    while (cur && cur !== document.documentElement && cur !== document.body) {
      const st = window.getComputedStyle(cur);
      const ox = st.overflowX;
      if ((ox === 'auto' || ox === 'scroll') && cur.scrollWidth > cur.clientWidth + 1) {
        const cr = cur.getBoundingClientRect();
        if (cr.right <= vw + tolerancePx && cr.left >= -tolerancePx) {
          return true;
        }
      }
      cur = parentAcrossShadow(cur);
    }
    return false;
  }

  function walk(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node = walker.currentNode;
    while (node) {
      if (node.nodeType === 1) {
        const tag = node.tagName ? node.tagName.toUpperCase() : '';
        if (!skipTags.has(tag)) {
          const st = window.getComputedStyle(node);
          if (st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0) {
            const rect = node.getBoundingClientRect();
            if (rect.width > 1 && rect.height > 1 && rect.right > vw + tolerancePx) {
              if (!insideFittingScrollContainer(node)) {
                const txt = (node.innerText || node.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 80);
                issues.push({
                  tag: tag.toLowerCase(),
                  text: txt,
                  left: Math.round(rect.left),
                  right: Math.round(rect.right),
                  width: Math.round(rect.width),
                  viewport_width: vw,
                });
              }
            }
          }
        }
        if (node.shadowRoot) {
          walk(node.shadowRoot);
        }
      }
      node = walker.nextNode();
    }
  }

  if (document.body) {
    walk(document.body);
  }
  return {
    viewport_width: vw,
    document_scroll_width: document.documentElement.scrollWidth,
    issues: issues.slice(0, 25),
    total_issue_count: issues.length,
  };
}"""


class ElementOverflowIssue(BaseModel):
    """Single element extending beyond the desktop viewport without a fitting scroll container."""

    viewport: str
    context: str
    tag: str
    text: str = ""
    left: int
    right: int
    width: int
    viewport_width: int


class BrowserScenarioStep(BaseModel):
    """Data-driven desktop browser scenario action."""

    action: Literal["expect_text", "click_tab", "step_slider", "fill_sql", "check_overflow"]
    target: str = ""
    value: str = ""
    steps: int = 1
    timeout_ms: int = 15000


class BrowserStepOutcome(BaseModel):
    """Execution result for one scenario or layout check."""

    step: str
    passed: bool
    detail: str = ""


class BrowserCheckReport(BaseModel):
    """Structured desktop browser verification report."""

    notebook_path: str
    passed: bool
    browser_executable: str | None = None
    viewports_checked: list[str] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)
    overflow_issues: list[ElementOverflowIssue] = Field(default_factory=list)
    step_outcomes: list[BrowserStepOutcome] = Field(default_factory=list)
    offline_html_checked: bool = False
    offline_external_requests: list[str] = Field(default_factory=list)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def find_browser_executable() -> str | None:
    """Locate an installed Chrome/Edge binary on Windows/macOS/Linux, or None for Playwright default."""
    env_override = os.environ.get("NOUC_BROWSER_EXECUTABLE")
    if env_override and Path(env_override).is_file():
        return env_override
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
        Path("/usr/bin/google-chrome"),
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def resolve_launch_kwargs(playwright: Any) -> tuple[dict[str, Any], str | None]:
    """Use explicit override or Playwright's bundled Chromium when installed, else system Chrome/Edge."""
    kwargs: dict[str, Any] = {
        "headless": True,
        "args": ["--disable-gpu", "--no-first-run", "--no-proxy-server"],
    }
    env_override = os.environ.get("NOUC_BROWSER_EXECUTABLE")
    if env_override and Path(env_override).is_file():
        kwargs["executable_path"] = env_override
        return kwargs, env_override

    bundled = getattr(playwright.chromium, "executable_path", None)
    if isinstance(bundled, str) and Path(bundled).is_file():
        return kwargs, bundled

    fallback = find_browser_executable()
    if fallback:
        kwargs["executable_path"] = fallback
    return kwargs, fallback


def _wait_for_http(url: str, proc: subprocess.Popen[str], timeout: float = 45.0) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=2)
            raise RuntimeError(
                f"Marimo server exited early (rc={proc.returncode}): {(err or out)[-600:]}"
            )
        try:
            with opener.open(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.35)
    raise TimeoutError(f"Server at {url} did not become ready within {timeout}s: {last_err}")


def _stop_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def inspect_page_overflow(
    page: Any,
    *,
    viewport_label: str,
    context: str,
    tolerance_px: int = 2,
) -> list[ElementOverflowIssue]:
    """Run element-by-element overflow detection across light DOM and open shadow roots."""
    payload = page.evaluate(CHECK_ELEMENT_OVERFLOW_JS, tolerance_px)
    issues: list[ElementOverflowIssue] = []
    for item in payload.get("issues", []):
        issues.append(
            ElementOverflowIssue(
                viewport=viewport_label,
                context=context,
                tag=str(item.get("tag", "")),
                text=str(item.get("text", "")),
                left=int(item.get("left", 0)),
                right=int(item.get("right", 0)),
                width=int(item.get("width", 0)),
                viewport_width=int(item.get("viewport_width", 0)),
            )
        )
    if payload.get("document_scroll_width", 0) > payload.get("viewport_width", 0) + tolerance_px and not issues:
        issues.append(
            ElementOverflowIssue(
                viewport=viewport_label,
                context=context,
                tag="html",
                text="documentElement horizontal overflow",
                left=0,
                right=int(payload["document_scroll_width"]),
                width=int(payload["document_scroll_width"]),
                viewport_width=int(payload["viewport_width"]),
            )
        )
    return issues


def load_browser_scenario(path: Path) -> list[BrowserScenarioStep]:
    """Load data-driven browser scenario steps from a JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("steps", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError(f"Expected JSON list or {{\"steps\": [...]}} in {path}")
    return [BrowserScenarioStep.model_validate(item) for item in items]


def default_nouc_browser_scenario(
    *,
    expected_baseline_text: str | None = None,
    expected_shocked_text: str | None = None,
    expected_invariant_text: str | None = None,
) -> list[BrowserScenarioStep]:
    """Standard interactive verification flow for a generated Nouc Marimo 0.26+ notebook."""
    steps: list[BrowserScenarioStep] = [
        BrowserScenarioStep(action="expect_text", target="Active scenario: +0.0%"),
    ]
    if expected_baseline_text:
        steps.append(BrowserScenarioStep(action="expect_text", target=expected_baseline_text))
    if expected_invariant_text:
        steps.append(BrowserScenarioStep(action="expect_text", target=expected_invariant_text))
    steps.append(BrowserScenarioStep(action="check_overflow", target="overview_baseline"))

    # Step slider notch-by-notch (+10% = 2 steps of 5%)
    steps.append(BrowserScenarioStep(action="step_slider", value="ArrowRight", steps=2))
    steps.append(BrowserScenarioStep(action="expect_text", target="Active scenario: +10.0%"))
    if expected_shocked_text:
        steps.append(BrowserScenarioStep(action="expect_text", target=expected_shocked_text))
    if expected_invariant_text:
        steps.append(BrowserScenarioStep(action="expect_text", target=expected_invariant_text))
    steps.append(BrowserScenarioStep(action="check_overflow", target="overview_plus10"))

    # Lineage & quality tab
    steps.append(BrowserScenarioStep(action="click_tab", target="Lineage & quality"))
    steps.append(BrowserScenarioStep(action="expect_text", target="Calculation lineage & data quality"))
    steps.append(BrowserScenarioStep(action="check_overflow", target="lineage_tab"))

    # SQL explorer tab + read_csv block + verify tab stays active after edit
    steps.append(BrowserScenarioStep(action="click_tab", target="SQL explorer"))
    steps.append(BrowserScenarioStep(action="expect_text", target="Read-only SQL explorer"))
    steps.append(
        BrowserScenarioStep(
            action="fill_sql",
            value="SELECT * FROM read_csv('secret.csv')",
            target="Query rejected or failed",
        )
    )
    steps.append(BrowserScenarioStep(action="expect_text", target="Read-only SQL explorer"))
    steps.append(BrowserScenarioStep(action="check_overflow", target="sql_tab"))
    return steps


def run_browser_check(
    notebook: Path,
    *,
    viewports: tuple[tuple[int, int], ...] = DEFAULT_VIEWPORTS,
    scenario: list[BrowserScenarioStep] | None = None,
    offline_html: Path | None = None,
    expected_baseline_text: str | None = None,
    expected_shocked_text: str | None = None,
    expected_invariant_text: str | None = None,
    startup_timeout: float = 45.0,
) -> BrowserCheckReport:
    """Launch `marimo run` for ``notebook`` and exercise it in real headless Chromium (zero GPU)."""
    try:
        pw_sync = importlib.import_module("playwright.sync_api")
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run with `uv run --with playwright nouc check-browser ...` "
            "or install the optional `nouc-studio[browser]` extra."
        ) from exc

    resolved_nb = notebook.resolve()
    steps = scenario or default_nouc_browser_scenario(
        expected_baseline_text=expected_baseline_text,
        expected_shocked_text=expected_shocked_text,
        expected_invariant_text=expected_invariant_text,
    )
    exe: str | None = None
    port = _find_free_port()
    url = f"http://localhost:{port}/"
    cmd = marimo_server_command(resolved_nb, edit=False, headless=True, port=port, no_token=True)
    env = {**os.environ, "MARIMO_SERVER_SKIP_UPDATE_CHECK": "1", "PYTHONIOENCODING": "utf-8"}

    console_errors: list[str] = []
    page_errors: list[str] = []
    overflow_issues: list[ElementOverflowIssue] = []
    outcomes: list[BrowserStepOutcome] = []
    offline_external: list[str] = []
    checked_viewports: list[str] = []

    server_proc = subprocess.Popen(
        cmd,
        cwd=resolved_nb.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        _wait_for_http(url, server_proc, timeout=startup_timeout)
        with pw_sync.sync_playwright() as playwright:
            launch_kwargs, exe = resolve_launch_kwargs(playwright)
            browser = playwright.chromium.launch(**launch_kwargs)
            try:
                first_w, first_h = viewports[0]
                first_vp = f"{first_w}x{first_h}"
                checked_viewports.append(first_vp)
                ctx = browser.new_context(viewport={"width": first_w, "height": first_h})
                page = ctx.new_page()
                page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                page.goto(url, wait_until="networkidle", timeout=int(startup_timeout * 1000))

                for step in steps:
                    label = f"{step.action}:{step.target or step.value}"
                    try:
                        if step.action == "expect_text":
                            page.get_by_text(step.target).first.wait_for(timeout=step.timeout_ms)
                            outcomes.append(BrowserStepOutcome(step=label, passed=True, detail="visible"))
                        elif step.action == "click_tab":
                            page.get_by_role("tab", name=step.target).click(timeout=step.timeout_ms)
                            page.wait_for_timeout(600)
                            outcomes.append(BrowserStepOutcome(step=label, passed=True, detail="clicked"))
                        elif step.action == "step_slider":
                            slider = page.locator('[role="slider"]').first
                            slider.wait_for(timeout=step.timeout_ms)
                            key = step.value or "ArrowRight"
                            moved = 0
                            for _ in range(max(1, step.steps)):
                                before = slider.get_attribute("aria-valuenow")
                                slider.focus()
                                page.keyboard.press(key)
                                changed = False
                                deadline = time.monotonic() + min(step.timeout_ms / 1000.0, 5.0)
                                retried = False
                                while time.monotonic() < deadline:
                                    after = slider.get_attribute("aria-valuenow")
                                    if before is None or after != before:
                                        changed = True
                                        break
                                    if not retried and time.monotonic() > deadline - 2.5:
                                        slider.focus()
                                        page.keyboard.press(key)
                                        retried = True
                                    page.wait_for_timeout(100)
                                if not changed:
                                    raise TimeoutError(
                                        f"Slider value did not advance from {before!r} after {key}"
                                    )
                                moved += 1
                                page.wait_for_timeout(250)
                            outcomes.append(
                                BrowserStepOutcome(
                                    step=label,
                                    passed=True,
                                    detail=f"{key} x{moved} (value={slider.get_attribute('aria-valuenow')})",
                                )
                            )
                        elif step.action == "fill_sql":
                            ta = page.locator("textarea").first
                            ta.wait_for(timeout=step.timeout_ms)
                            ta.fill(step.value)
                            ta.blur()
                            if step.target:
                                page.get_by_text(step.target).first.wait_for(timeout=step.timeout_ms)
                            outcomes.append(BrowserStepOutcome(step=label, passed=True, detail="sql verified"))
                        elif step.action == "check_overflow":
                            page.wait_for_timeout(400)
                            found = inspect_page_overflow(
                                page,
                                viewport_label=first_vp,
                                context=step.target or "page",
                            )
                            overflow_issues.extend(found)
                            outcomes.append(
                                BrowserStepOutcome(
                                    step=label,
                                    passed=len(found) == 0,
                                    detail="0 overflowing elements" if not found else f"{len(found)} clipped/overflowing elements",
                                )
                            )
                    except Exception as exc:
                        outcomes.append(BrowserStepOutcome(step=label, passed=False, detail=str(exc)[:300]))
                        break

                # Check every additional desktop viewport (e.g. 1280x800) across all three tabs
                for w, h in viewports[1:]:
                    vp = f"{w}x{h}"
                    checked_viewports.append(vp)
                    page.set_viewport_size({"width": w, "height": h})
                    for tab_name in ("Overview & scenarios", "Lineage & quality", "SQL explorer"):
                        try:
                            page.get_by_role("tab", name=tab_name).click(timeout=10000)
                            page.wait_for_timeout(600)
                            found = inspect_page_overflow(page, viewport_label=vp, context=tab_name)
                            overflow_issues.extend(found)
                            outcomes.append(
                                BrowserStepOutcome(
                                    step=f"overflow:{vp}:{tab_name}",
                                    passed=len(found) == 0,
                                    detail="0 overflowing elements" if not found else f"{len(found)} clipped/overflowing elements",
                                )
                            )
                        except Exception as exc:
                            outcomes.append(
                                BrowserStepOutcome(step=f"overflow:{vp}:{tab_name}", passed=False, detail=str(exc)[:300])
                            )
                ctx.close()

                # Optional air-gapped offline HTML verification
                if offline_html is not None and offline_html.is_file():
                    off_ctx = browser.new_context(viewport={"width": viewports[-1][0], "height": viewports[-1][1]})
                    off_page = off_ctx.new_page()
                    off_page.on("console", lambda m: console_errors.append(f"[offline] {m.text}") if m.type == "error" else None)
                    off_page.on("pageerror", lambda err: page_errors.append(f"[offline] {err}"))

                    def _block_external(route: Any) -> None:
                        req_url = route.request.url
                        if req_url.startswith(("file://", "data:")):
                            route.continue_()
                        else:
                            offline_external.append(req_url)
                            route.abort()

                    off_page.route("**/*", _block_external)
                    off_page.goto(offline_html.resolve().as_uri(), wait_until="load", timeout=15000)
                    vp_off = f"{viewports[-1][0]}x{viewports[-1][1]}"
                    found_off = inspect_page_overflow(off_page, viewport_label=vp_off, context="offline_html")
                    overflow_issues.extend(found_off)

                    options = off_page.locator("#state-select option").evaluate_all("els => els.map(e => e.value)")
                    states_ok = True
                    for opt in options:
                        off_page.select_option("#state-select", opt)
                        if not off_page.locator(f'section[data-state="{opt}"]').is_visible():
                            states_ok = False
                    outcomes.append(
                        BrowserStepOutcome(
                            step="offline_html",
                            passed=states_ok and len(offline_external) == 0 and len(found_off) == 0,
                            detail=f"states={options}, external_requests={len(offline_external)}, overflow={len(found_off)}",
                        )
                    )
                    off_ctx.close()
            finally:
                browser.close()
    finally:
        _stop_process_tree(server_proc)

    all_ok = (
        len(console_errors) == 0
        and len(page_errors) == 0
        and len(overflow_issues) == 0
        and len(offline_external) == 0
        and all(o.passed for o in outcomes)
    )
    return BrowserCheckReport(
        notebook_path=str(resolved_nb),
        passed=all_ok,
        browser_executable=exe,
        viewports_checked=checked_viewports,
        console_errors=console_errors,
        page_errors=page_errors,
        overflow_issues=overflow_issues,
        step_outcomes=outcomes,
        offline_html_checked=offline_html is not None and offline_html.is_file(),
        offline_external_requests=offline_external,
    )
