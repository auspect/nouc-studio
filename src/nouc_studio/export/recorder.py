"""Lightweight multi-state notebook recording and offline rendering via `marimo-export` 0.3+.

`marimo-export` drives Marimo 0.26+ over Host Protocol v1 without pinning Marimo's
version and without Deno or `marimo-studio`. Recordings store SHA-256 content-addressed
states and typed media (JSON, Apache Arrow streams, HTML) verifiable without Marimo.
"""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import sys
import time
import uuid
from html import escape
from pathlib import Path
from typing import Any

import polars as pl
import yaml
from marimo_export import RecordingError, RecordingPlan, open_recording, record_notebook
from marimo_export.host import MarimoLauncher
from pydantic import BaseModel, Field

DEFAULT_SCENARIO_STATES: dict[str, dict[str, Any]] = {
    "baseline": {},
    "downside": {"shock_pct": -10.0},
    "upside": {"shock_pct": 10.0},
}


class RecordingExportReport(BaseModel):
    """Measured summary of a verified `marimo-export` Recording v1 artifact."""

    notebook_path: str
    plan_path: str
    output_dir: str
    default_state: str
    states: list[str] = Field(default_factory=list)
    file_count: int
    total_bytes: int
    duration_seconds: float
    verified: bool
    offline_html_path: str | None = None


def write_default_recording_plan(
    plan_path: Path,
    *,
    states: dict[str, dict[str, Any]] | None = None,
    default_state: str = "baseline",
) -> Path:
    """Write a `marimo-export` 0.3+ recording plan capturing metrics, lineage, QA, and datasets."""
    plan_doc: dict[str, Any] = {
        "default_state": default_state,
        "states": states if states is not None else DEFAULT_SCENARIO_STATES,
        "outputs": [],
        "widgets": False,
        "reads": {
            "metrics_summary": {
                "variable": "metrics_summary",
                "accept": ["application/json"],
            },
            "metrics_table": {
                "variable": "metrics_table",
                "accept": ["application/vnd.apache.arrow.stream", "application/json"],
            },
            "active_dataset": {
                "variable": "active_dataset",
                "accept": ["application/vnd.apache.arrow.stream", "application/json"],
            },
            "selected_trace": {
                "variable": "selected_trace",
                "accept": ["application/json"],
            },
            "qa_table": {
                "variable": "qa_table",
                "accept": ["application/vnd.apache.arrow.stream", "application/json"],
            },
        },
    }
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(yaml.safe_dump(plan_doc, sort_keys=False), encoding="utf-8")
    return plan_path


def _replace_existing_directory(staged: Path, destination: Path) -> None:
    """Swap a verified staged recording into an existing destination while preserving rollback."""
    # Keep sibling temp names short so Windows MAX_PATH (260 chars) is never exceeded.
    backup = destination.parent / f".b{uuid.uuid4().hex[:4]}"
    os.replace(destination, backup)
    try:
        os.replace(staged, destination)
    except BaseException:
        if not destination.exists() and backup.exists():
            os.replace(backup, destination)
        raise
    shutil.rmtree(backup)


def record_notebook_states(
    notebook_path: Path,
    output_dir: Path,
    *,
    plan_path: Path | None = None,
    replace: bool = False,
    render_offline_html: bool = False,
    timeout: float = 120.0,
) -> RecordingExportReport:
    """Record selected notebook states over Host Protocol v1 and cryptographically verify them."""
    resolved_nb = notebook_path.resolve()
    resolved_out = output_dir.resolve()
    resolved_plan = (plan_path or (resolved_nb.parent / "recording.plan.yaml")).resolve()
    if not resolved_plan.is_file():
        write_default_recording_plan(resolved_plan)

    plan = RecordingPlan.from_file(resolved_plan)
    launcher = MarimoLauncher(command=(sys.executable, "-m", "marimo"))
    env = {**os.environ, "MARIMO_SERVER_SKIP_UPDATE_CHECK": "1", "PYTHONIOENCODING": "utf-8"}

    t0 = time.perf_counter()
    # When replacing an existing recording directory, stage into a fresh sibling directory first
    # and swap only after cryptographic verification. This keeps previous output intact on failure
    # and avoids a marimo-export 0.3.0 Linux libacl bug where `acl_copy_ext` padding bytes differ
    # across heap allocations and falsely trigger `destination_changed` on `--replace`.
    stage_for_replace = replace and (resolved_out.exists() or resolved_out.is_symlink())
    if stage_for_replace:
        if resolved_out.is_symlink() or not resolved_out.is_dir():
            raise ValueError(f"Destination must be a real directory: {resolved_out}")
        if resolved_nb.is_relative_to(resolved_out):
            raise ValueError("The recording destination contains its source notebook.")
        # Keep the sibling staging directory name shorter than `recording` for Windows MAX_PATH safety.
        staging_dir = resolved_out.parent / f".r{uuid.uuid4().hex[:4]}"
        try:
            staged_rec = asyncio.run(
                record_notebook(
                    resolved_nb,
                    staging_dir,
                    plan=plan,
                    replace=False,
                    launcher=launcher,
                    environment=env,
                    exclude=("__marimo__", "recording", resolved_out.name, staging_dir.name),
                    timeout=timeout,
                    startup_timeout=min(60.0, timeout),
                )
            )
            staged_rec.verify()
            _replace_existing_directory(staging_dir, resolved_out)
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
        recording = open_recording(resolved_out)
        recording.verify()
    else:
        recording = asyncio.run(
            record_notebook(
                resolved_nb,
                resolved_out,
                plan=plan,
                replace=replace,
                launcher=launcher,
                environment=env,
                exclude=("__marimo__", "recording", resolved_out.name),
                timeout=timeout,
                startup_timeout=min(60.0, timeout),
            )
        )
        recording.verify()
    elapsed = round(time.perf_counter() - t0, 2)

    files = [p for p in resolved_out.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)
    aliases = [name for descriptor in recording.states for name in descriptor.names]

    html_path: str | None = None
    if render_offline_html:
        html_dest = resolved_out.parent / f"{resolved_nb.stem}_offline_report.html"
        render_offline_html_from_recording(resolved_out, html_dest)
        html_path = str(html_dest)

    return RecordingExportReport(
        notebook_path=str(resolved_nb),
        plan_path=str(resolved_plan),
        output_dir=str(resolved_out),
        default_state=recording.default_state,
        states=aliases,
        file_count=len(files),
        total_bytes=total_bytes,
        duration_seconds=elapsed,
        verified=True,
        offline_html_path=html_path,
    )


def verify_recording(recording_dir: Path) -> tuple[bool, str]:
    """Open and SHA-256 verify a Recording v1 directory without requiring Marimo."""
    try:
        rec = open_recording(recording_dir)
        rec.verify()
        return True, f"Verified {len(rec.states)} states (default={rec.default_state})."
    except (RecordingError, OSError, ValueError) as exc:
        return False, str(exc)


def read_recording_state(recording_dir: Path, state_alias: str | None = None) -> dict[str, Any]:
    """Read verified JSON and decoded Polars Arrow tables from one recorded state."""
    rec = open_recording(recording_dir)
    rec.verify()
    alias = state_alias or rec.default_state
    state = rec.state(alias)
    result: dict[str, Any] = {"state": alias, "inputs": dict(state.inputs)}

    for name in state.read_names:
        media = state.read(name)
        if media.mimetype == "application/json":
            result[name] = media.json()
        elif media.mimetype == "application/vnd.apache.arrow.stream":
            frame = pl.read_ipc_stream(io.BytesIO(media.bytes))
            result[name] = frame.to_dicts()
        else:
            result[name] = media.text()
    return result


def render_offline_html_from_recording(recording_dir: Path, output_html: Path) -> Path:
    """Build a zero-CDN, `file://`-openable interactive HTML report from a verified recording."""
    rec = open_recording(recording_dir)
    rec.verify()

    state_sections: list[str] = []
    options_html: list[str] = []
    for descriptor in rec.states:
        alias = descriptor.names[0]
        state = rec.state(alias)
        summary = state.read("metrics_summary").json() if "metrics_summary" in state.read_names else {}
        trace = state.read("selected_trace").json() if "selected_trace" in state.read_names else {}
        qa_rows: list[dict[str, Any]] = []
        if "qa_table" in state.read_names:
            qa_media = state.read("qa_table")
            if qa_media.mimetype == "application/vnd.apache.arrow.stream":
                qa_rows = pl.read_ipc_stream(io.BytesIO(qa_media.bytes)).to_dicts()
            elif qa_media.mimetype == "application/json":
                raw_qa = qa_media.json()
                if isinstance(raw_qa, list):
                    qa_rows = [item for item in raw_qa if isinstance(item, dict)]
        selected_attr = " selected" if alias == rec.default_state else ""
        hidden_attr = "" if alias == rec.default_state else " hidden"
        options_html.append(f'<option value="{escape(alias)}"{selected_attr}>{escape(alias)}</option>')

        cards_html: list[str] = []
        rows_html: list[str] = []
        raw_metrics = summary.get("metrics") if isinstance(summary, dict) else None
        metrics = raw_metrics if isinstance(raw_metrics, list) else []
        for m in metrics:
            if not isinstance(m, dict):
                continue
            label = escape(str(m.get("label", "")))
            val = escape(str(m.get("display_value", "")))
            grade = escape(str(m.get("trust_grade", "C")))
            hrange = escape(str(m.get("heuristic_range_display", "Unknown")))
            src = escape(str(m.get("primary_source", "")))
            unit = str(m.get("unit") or "")
            raw_caveats = m.get("caveats")
            caveats_items = raw_caveats if isinstance(raw_caveats, list) else []
            caveats = escape("; ".join(str(c) for c in caveats_items) or "None")
            if len(cards_html) < 3 and unit not in ("rows", "sections"):
                cards_html.append(
                    f'<article class="card"><div class="card-head"><span>{label}</span>'
                    f'<span class="badge">Grade {grade}</span></div>'
                    f'<div class="metric-val">{val}</div>'
                    f'<div class="meta">Heuristic range: {hrange} · Source: {src}</div></article>'
                )
            rows_html.append(
                f"<tr><td>{label}</td><td><strong>{val}</strong></td><td>{hrange}</td>"
                f"<td>{grade}</td><td>{src}</td><td>{caveats}</td></tr>"
            )

        qa_html_rows = "".join(
            f"<tr><td>{escape(str(r.get('Table', '')))}</td>"
            f"<td>{escape(str(r.get('Steps', '')))}</td>"
            f"<td>{escape(str(r.get('Mean Pass Rate', '')))}</td>"
            f"<td>{escape(str(r.get('Failed Steps', 'None')))}</td>"
            f"<td>{escape(str(r.get('Status', '')))}</td></tr>"
            for r in qa_rows
        )
        qa_block = (
            f'<details open><summary>Data quality checks ({len(qa_rows)} tables)</summary>'
            f'<table><thead><tr><th>Table</th><th>Steps</th><th>Mean Pass Rate</th><th>Failed Steps</th><th>Status</th></tr></thead>'
            f'<tbody>{qa_html_rows}</tbody></table></details>'
            if qa_rows
            else ""
        )

        proof = escape(str(trace.get("natural_language_proof", ""))) if isinstance(trace, dict) else ""
        shock_val = summary.get("shock_pct", 0.0) if isinstance(summary, dict) else 0.0
        state_sections.append(
            f'<section data-state="{escape(alias)}"{hidden_attr}>'
            f'<p class="scenario-note">Recorded state: <strong>{escape(alias)}</strong> '
            f'(scenario shock: <code>{shock_val:+.1f}%</code> — scalable continuous metrics only; counts and rates stay fixed)</p>'
            f'<div class="cards">{"".join(cards_html)}</div>'
            f'<table><thead><tr><th>Metric</th><th>Value</th><th>Heuristic range</th>'
            f'<th>Grade</th><th>Source</th><th>Caveats</th></tr></thead>'
            f'<tbody>{"".join(rows_html)}</tbody></table>'
            f'{qa_block}'
            f'<details><summary>Selected calculation proof (SHA-256 provenance)</summary>'
            f'<pre>{proof}</pre></details></section>'
        )

    html_doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Nouc Studio — Verified Offline Report</title>
  <style>
    :root {{ --bg: #f8fafc; --surface: #ffffff; --ink: #0f172a; --muted: #475569; --border: #e2e8f0; --accent: #1d4ed8; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--ink); line-height: 1.5; }}
    header {{ background: var(--surface); border-bottom: 1px solid var(--border); padding: 1rem 1.5rem; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 1rem; }}
    main {{ max-width: 78rem; margin: 0 auto; padding: 1.5rem; }}
    h1 {{ margin: 0; font-size: 1.25rem; }}
    label {{ font-size: 0.875rem; font-weight: 600; color: var(--muted); margin-right: 0.5rem; }}
    select {{ font: inherit; padding: 0.4rem 0.75rem; border: 1px solid var(--border); border-radius: 0.5rem; background: var(--surface); }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr)); gap: 1rem; margin: 1rem 0 1.5rem; }}
    .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 0.75rem; padding: 1rem; }}
    .card-head {{ display: flex; justify-content: space-between; gap: 0.5rem; font-size: 0.85rem; color: var(--muted); font-weight: 600; }}
    .badge {{ background: #eff6ff; color: var(--accent); padding: 0.1rem 0.5rem; border-radius: 999px; font-size: 0.75rem; white-space: nowrap; }}
    .metric-val {{ font-size: 1.6rem; font-weight: 700; margin: 0.4rem 0; font-variant-numeric: tabular-nums; }}
    .meta {{ font-size: 0.78rem; color: var(--muted); }}
    table {{ width: 100%; border-collapse: collapse; background: var(--surface); border: 1px solid var(--border); border-radius: 0.5rem; overflow: hidden; font-size: 0.875rem; }}
    th, td {{ text-align: left; padding: 0.6rem 0.75rem; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    details {{ margin-top: 1.25rem; background: var(--surface); border: 1px solid var(--border); border-radius: 0.5rem; padding: 0.75rem 1rem; }}
    pre {{ white-space: pre-wrap; overflow-wrap: anywhere; font-size: 0.8rem; margin: 0.75rem 0 0; }}
    .scenario-note {{ margin: 0; color: var(--muted); font-size: 0.9rem; }}
  </style>
</head>
<body>
  <header>
    <h1>Verified Offline Analysis Report</h1>
    <div>
      <label for="state-select">Recorded scenario</label>
      <select id="state-select">{"".join(options_html)}</select>
    </div>
  </header>
  <main>
    {"".join(state_sections)}
  </main>
  <script>
    (() => {{
      const select = document.getElementById("state-select");
      const sections = [...document.querySelectorAll("section[data-state]")];
      const show = (name) => sections.forEach((s) => {{ s.hidden = s.dataset.state !== name; }});
      select.addEventListener("change", () => show(select.value));
      show(select.value);
    }})();
  </script>
</body>
</html>
"""
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_html.write_text(html_doc, encoding="utf-8")
    return output_html
