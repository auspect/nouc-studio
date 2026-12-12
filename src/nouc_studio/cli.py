"""Command-Line Interface (`nouc`) for Nouc Studio (Marimo 0.26+ & marimo-export 0.3+)."""

from __future__ import annotations

import importlib.metadata
import os
import subprocess
from pathlib import Path
from typing import Annotated, cast

import typer
from rich.console import Console
from rich.markup import escape as escape_markup
from rich.panel import Panel
from rich.table import Table

from nouc_studio.config import NoucConfig
from nouc_studio.export.recorder import (
    record_notebook_states,
    verify_recording,
)
from nouc_studio.friction import (
    DEFAULT_AGENTS_LINE_BUDGET,
    AdaptationLayer,
    AdaptationStatus,
    FrictionCause,
    FrictionKind,
    FrictionOrigin,
    audit_instruction_files,
    log_friction_event,
    record_adaptation,
    summarize_friction,
)
from nouc_studio.notebook.runner import (
    NotebookLaunchError,
    export_static_html,
    marimo_server_command,
)
from nouc_studio.pipeline.runner import AnalysisPipeline, EmptyIngestionError
from nouc_studio.verification.browser import (
    DEFAULT_VIEWPORTS,
    load_browser_scenario,
    run_browser_check,
)
from nouc_studio.verification.gate import VerificationGate, load_acceptance_checks
from nouc_studio.verification.introspection import verify_live_python_symbol

app = typer.Typer(
    name="nouc",
    help="Nouc Studio: Auditable analysis & evidence compiler on Marimo 0.26+ with marimo-export.",
    no_args_is_help=True,
)
friction_app = typer.Typer(
    name="friction",
    help="Project-local workflow friction journal and instruction adaptation loop (untracked in Git).",
    no_args_is_help=True,
)
app.add_typer(friction_app, name="friction")
console = Console()


@app.command("init")
def init_command(
    project_dir: Annotated[
        Path, typer.Argument(help="Project to configure; defaults to the current directory.")
    ] = Path("."),
    agent: Annotated[
        str, typer.Option("--agent", help="Agent layout: 'copilot' (AGENTS.md + .github + skills) or 'agents' (AGENTS.md + skills).")
    ] = "copilot",
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Inspect planned files without creating directories or files.")
    ] = False,
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Replace conflicting files, keeping local backups first.")
    ] = False,
) -> None:
    """Install bundled agent instructions and skills in a consumer project."""
    from nouc_studio.bootstrap import BootstrapError, initialize_project

    try:
        result = initialize_project(
            project_dir, agent=agent, dry_run=dry_run, overwrite=overwrite,
        )
    except (BootstrapError, OSError, ValueError) as exc:
        console.print(f"Setup stopped: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    table = Table(title=f"{agent} setup preview" if dry_run else f"{agent} project setup")
    table.add_column("Action")
    table.add_column("Project file")
    for entry in result.files:
        table.add_row(entry.action, entry.path)
    console.print(table)
    if result.backup_dir is not None:
        console.print(f"{'Planned backups' if dry_run else 'Backups'}: {result.backup_dir}", markup=False)
    if not dry_run:
        console.print(f"Project: {result.project_dir}", markup=False)
        console.print(
            "Consumer checks: uv run ruff check <your source paths>; "
            "uv run ty check <your source paths>; uv run pytest -v. "
            "Install nouc-studio[verify] if these tools are missing.",
            markup=False,
        )


@app.command("build")
def build_command(
    need: Annotated[
        str, typer.Option("--need", "-n", help="Expressed user need or analytical objective.")
    ],
    inputs: Annotated[
        list[Path],
        typer.Option("--input", "-i", help="Input files or directories (CSV, Excel, Parquet, PDF, DOCX, PPTX, MD, Code)."),
    ],
    output_dir: Annotated[
        Path, typer.Option("--output", "-o", help="Output directory for the generated Marimo 0.26+ app and evidence.")
    ] = Path("dist/analysis_app"),
    title: Annotated[
        str, typer.Option("--title", "-t", help="Application title.")
    ] = "Nouc Analysis Notebook",
    export: Annotated[
        bool, typer.Option("--export", help="Also capture a verified multi-state recording via marimo-export.")
    ] = False,
    offline_html: Annotated[
        bool, typer.Option("--offline-html", help="With --export, render a zero-CDN file:// interactive HTML report.")
    ] = False,
    run_ty: Annotated[bool, typer.Option("--ty", help="Include ty typecheck in verification.")] = False,
    run_mak: Annotated[bool, typer.Option("--mak", help="Require external `mak verifier` on PATH (fails if absent).")] = False,
    checks: Annotated[
        Path | None,
        typer.Option("--checks", help="JSON file of independently computed AcceptanceCheck expectations."),
    ] = None,
    allow_demo_fallback: Annotated[
        bool, typer.Option("--allow-demo-fallback", help="Explicitly allow synthetic fallback data if inputs are empty.")
    ] = False,
) -> None:
    """Run the deterministic 5-stage analysis pipeline on Marimo 0.26+."""
    cfg = NoucConfig()
    pipeline = AnalysisPipeline(config=cfg)

    console.print(
        Panel.fit(
            f"[bold]Objective:[/bold] {need}\n"
            f"[bold]Inputs:[/bold] {[str(p) for p in inputs]}\n"
            f"[bold]Output Directory:[/bold] {output_dir}",
            title="Nouc Studio Build (Marimo 0.26+)",
        )
    )

    try:
        with console.status("Running pipeline...") as status:
            report = pipeline.run(
                user_need=need,
                input_paths=inputs,
                output_dir=output_dir,
                app_title=title,
                acceptance_checks=checks,
                allow_demo_fallback=allow_demo_fallback,
                run_ty=run_ty,
                run_mak=run_mak,
                export_recording=export,
                render_offline_html=offline_html,
                on_stage=lambda stage_id, label: status.update(f"[cyan]{stage_id}[/cyan]: {label}"),
            )
    except (EmptyIngestionError, RuntimeError, ValueError, OSError) as exc:
        console.print(f"Build stopped: {exc}", markup=False)
        raise typer.Exit(code=1) from exc

    stage_table = Table(title="Pipeline Execution Telemetry")
    stage_table.add_column("Stage", style="cyan")
    stage_table.add_column("Status")
    stage_table.add_column("Duration (ms)", justify="right")
    stage_table.add_column("Summary")
    for step in report.stage_telemetry:
        stage_table.add_row(step.stage_id, step.status, f"{step.duration_ms:.1f}", step.summary)
    console.print(stage_table)

    kpi_table = Table(title="Computed Metrics, Lineage & Heuristic Uncertainty")
    kpi_table.add_column("Metric ID", style="cyan")
    kpi_table.add_column("Label")
    kpi_table.add_column("Value", justify="right", style="bold")
    kpi_table.add_column("Grade", justify="center")
    kpi_table.add_column("Method")
    kpi_table.add_column("Heuristic Range", justify="right")
    for trace in report.traces:
        u = trace.propagated_uncertainty
        rng_str = f"[{u.heuristic_range[0]}, {u.heuristic_range[1]}]" if u.heuristic_range else "Unknown"
        kpi_table.add_row(
            trace.metric_node.node_id,
            trace.metric_node.label,
            f"{trace.metric_node.value_preview} {trace.metric_node.unit or ''}".strip(),
            u.trust_grade.value,
            u.uncertainty_method,
            rng_str,
        )
    console.print(kpi_table)

    for warning in report.warnings:
        console.print(f"Warning: {warning}", markup=False)

    if not report.all_passed:
        console.print("Build verification failed.", markup=False)
        console.print(
            f"Inspect {output_dir / 'pipeline_report.json'} and run "
            f'nouc verify "{report.notebook_bundle.notebook_path}" --ty.',
            markup=False,
        )
        raise typer.Exit(code=1)

    lines = [
        "[bold green]Build and verification gates passed.[/bold green]",
        f"- Notebook: [cyan]{escape_markup(report.notebook_bundle.notebook_path)}[/cyan]",
        f"- Lineage DAG ({report.lineage_node_count} nodes, {report.lineage_edge_count} edges): [cyan]{escape_markup(report.notebook_bundle.lineage_json_path)}[/cyan]",
        f"- Run App (Marimo 0.26+): [bold yellow]{escape_markup(report.notebook_bundle.launch_run_command)}[/bold yellow]",
        f"- Edit / Pair: [bold yellow]{escape_markup(report.notebook_bundle.launch_edit_command)}[/bold yellow]",
        f"- Lightweight Recording: [bold yellow]{escape_markup(report.notebook_bundle.export_recording_command)}[/bold yellow]",
    ]
    if report.recording_report is not None:
        lines.append(
            f"- Verified Recording ({len(report.recording_report.states)} states, "
            f"{report.recording_report.total_bytes} B): [cyan]{escape_markup(report.recording_report.output_dir)}[/cyan]"
        )
    console.print(Panel.fit("\n".join(lines), title="Nouc Analysis App"))


@app.command("run")
def run_command(
    notebook: Annotated[
        Path, typer.Argument(help="Notebook path (default app.py).", envvar="NOUC_NOTEBOOK")
    ] = Path("app.py"),
    headless: Annotated[bool, typer.Option("--headless", help="Start without opening a browser.")] = False,
    port: Annotated[int | None, typer.Option("--port", min=1, max=65535)] = None,
    no_token: Annotated[bool, typer.Option("--no-token", help="Disable auth token for local automation.")] = False,
) -> None:
    """Serve the generated notebook natively on Marimo 0.26+ (no Studio build step)."""
    try:
        command = marimo_server_command(notebook, edit=False, headless=headless, port=port, no_token=no_token)
    except NotebookLaunchError as exc:
        console.print(f"Run stopped: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    env = {**os.environ, "MARIMO_SERVER_SKIP_UPDATE_CHECK": "1"}
    result = subprocess.run(command, check=False, env=env)
    raise typer.Exit(code=result.returncode)


@app.command("edit")
def edit_command(
    notebook: Annotated[
        Path, typer.Argument(help="Notebook path (default app.py).", envvar="NOUC_NOTEBOOK")
    ] = Path("app.py"),
    headless: Annotated[bool, typer.Option("--headless", help="Start without opening a browser.")] = False,
    port: Annotated[int | None, typer.Option("--port", min=1, max=65535)] = None,
    no_token: Annotated[bool, typer.Option("--no-token", help="Disable auth token for local `marimo pair`.")] = False,
) -> None:
    """Open the notebook in Marimo 0.26+ editor with --watch (compatible with `marimo pair`)."""
    try:
        command = marimo_server_command(notebook, edit=True, headless=headless, port=port, no_token=no_token)
    except NotebookLaunchError as exc:
        console.print(f"Edit stopped: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    env = {**os.environ, "MARIMO_SERVER_SKIP_UPDATE_CHECK": "1"}
    result = subprocess.run(command, check=False, env=env)
    raise typer.Exit(code=result.returncode)


@app.command("export")
def export_command(
    notebook: Annotated[Path, typer.Argument(help="Path to the Marimo 0.26+ notebook (.py).")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Destination directory (recording) or HTML file.")] = Path("dist/recording"),
    plan: Annotated[Path | None, typer.Option("--plan", help="Path to marimo-export plan YAML.")] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Export format: 'recording' (marimo-export 0.3+) or 'html' (marimo export html).")] = "recording",
    replace: Annotated[bool, typer.Option("--replace", help="Replace an existing recording directory.")] = False,
    offline_html: Annotated[bool, typer.Option("--offline-html", help="Also emit a zero-CDN interactive file:// HTML viewer from the recording.")] = False,
) -> None:
    """Export verified multi-state recordings (`marimo-export 0.3+`) or static HTML snapshots."""
    if fmt == "html":
        try:
            dest = export_static_html(notebook, output)
        except NotebookLaunchError as exc:
            console.print(f"Export failed: {exc}", markup=False)
            raise typer.Exit(code=1) from exc
        console.print(f"Exported static HTML snapshot: {dest}", markup=False)
        return

    if fmt != "recording":
        console.print(f"Unsupported --format '{fmt}'. Choose 'recording' or 'html'.", markup=False)
        raise typer.Exit(code=1)

    try:
        rep = record_notebook_states(
            notebook,
            output,
            plan_path=plan,
            replace=replace,
            render_offline_html=offline_html,
        )
    except Exception as exc:
        console.print(f"Recording export failed: {exc}", markup=False)
        raise typer.Exit(code=1) from exc

    console.print(
        Panel.fit(
            f"[bold green]Verified marimo-export Recording v1[/bold green]\n"
            f"- Output: [cyan]{rep.output_dir}[/cyan]\n"
            f"- States ({len(rep.states)}): {', '.join(rep.states)} (default={rep.default_state})\n"
            f"- Footprint: {rep.file_count} files, {rep.total_bytes} bytes ({rep.duration_seconds}s)"
            + (f"\n- Offline HTML Viewer: [cyan]{rep.offline_html_path}[/cyan]" if rep.offline_html_path else ""),
            title="marimo-export 0.3+",
        )
    )


@app.command("verify")
def verify_command(
    notebook: Annotated[Path, typer.Argument(help="Path to the Marimo notebook (.py) to verify.")],
    run_ty: Annotated[bool, typer.Option("--ty", help="Run ty typecheck.")] = False,
    run_mak: Annotated[bool, typer.Option("--mak", help="Require external `mak verifier` on PATH (fails if absent).")] = False,
    checks: Annotated[
        Path | None,
        typer.Option("--checks", help="JSON file of independently computed AcceptanceCheck expectations."),
    ] = None,
    recording: Annotated[Path | None, typer.Option("--recording", help="Also verify a marimo-export recording directory.")] = None,
) -> None:
    """Run deterministic checks: marimo check --strict, session, ruff, numeric oracle, optional ty/mak/recording."""
    cfg = NoucConfig()
    gate = VerificationGate(cwd=cfg.project_root, monty_timeout_secs=cfg.monty_timeout_ms / 1000.0)
    try:
        loaded_checks = load_acceptance_checks(checks) if checks is not None else None
    except (OSError, ValueError) as exc:
        console.print(f"Invalid --checks file: {exc}", markup=False)
        raise typer.Exit(code=1) from exc

    report = gate.verify_notebook(
        notebook,
        acceptance_checks=loaded_checks,
        run_ty=run_ty,
        run_session=True,
        run_mak=run_mak,
        recording_dir=recording,
    )
    tbl = Table(title=f"Verification Gate Report: {notebook.name}")
    tbl.add_column("Stage", style="cyan")
    tbl.add_column("Status")
    tbl.add_column("Duration (ms)", justify="right")
    tbl.add_column("Diagnostics")
    for chk in report.checks:
        status = "[yellow]SKIP[/yellow]" if chk.skipped else ("[green]PASS[/green]" if chk.passed else "[red]FAIL[/red]")
        detail = "; ".join(chk.diagnostics[:3]) if chk.diagnostics else "Clean"
        tbl.add_row(chk.stage.value, status, f"{chk.duration_ms:.1f}", detail)
    console.print(tbl)
    if not report.all_passed:
        raise typer.Exit(code=1)


@app.command("check-browser")
def check_browser_command(
    notebook: Annotated[Path, typer.Argument(help="Path to the Marimo 0.26+ notebook (.py) to exercise in headless Chromium.")],
    scenario: Annotated[
        Path | None,
        typer.Option("--scenario", help="Optional JSON file of BrowserScenarioStep actions."),
    ] = None,
    offline_html: Annotated[
        Path | None,
        typer.Option("--offline-html", help="Optional offline HTML report to verify under file:// with network blocked."),
    ] = None,
    expect_baseline: Annotated[
        str | None,
        typer.Option("--expect-baseline", help="Substring expected on initial baseline overview."),
    ] = None,
    expect_shocked: Annotated[
        str | None,
        typer.Option("--expect-shocked", help="Substring expected after +10% slider adjustment."),
    ] = None,
    expect_invariant: Annotated[
        str | None,
        typer.Option("--expect-invariant", help="Substring expected to stay unchanged after scenario shock."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the full structured report as JSON.")] = False,
) -> None:
    """Exercise the running Marimo app in headless Chromium (1440x900 & 1280x800, element-level overflow check)."""
    try:
        steps = load_browser_scenario(scenario) if scenario is not None else None
        report = run_browser_check(
            notebook,
            viewports=DEFAULT_VIEWPORTS,
            scenario=steps,
            offline_html=offline_html,
            expected_baseline_text=expect_baseline,
            expected_shocked_text=expect_shocked,
            expected_invariant_text=expect_invariant,
        )
    except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
        console.print(f"Browser check failed to run: {exc}", markup=False)
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        tbl = Table(title=f"Desktop Browser Verification ({', '.join(report.viewports_checked)})")
        tbl.add_column("Check", style="cyan")
        tbl.add_column("Status")
        tbl.add_column("Detail")
        for outcome in report.step_outcomes:
            tbl.add_row(outcome.step, "[green]PASS[/green]" if outcome.passed else "[red]FAIL[/red]", outcome.detail)
        console.print(tbl)
        for issue in report.overflow_issues[:10]:
            console.print(
                f"Overflow [{issue.viewport} / {issue.context}] <{issue.tag}> "
                f"right={issue.right}px > viewport={issue.viewport_width}px ({issue.text!r})",
                markup=False,
            )
        for err in report.console_errors[:5]:
            console.print(f"Console error: {err}", markup=False)
        for err in report.page_errors[:5]:
            console.print(f"Page error: {err}", markup=False)

    if not report.passed:
        raise typer.Exit(code=1)


@app.command("verify-recording")
def verify_recording_command(
    recording_dir: Annotated[Path, typer.Argument(help="Path to a marimo-export Recording v1 directory.")],
) -> None:
    """Cryptographically verify a `marimo-export` recording directory without launching Marimo."""
    ok, detail = verify_recording(recording_dir)
    console.print(detail, markup=False)
    if not ok:
        raise typer.Exit(code=1)


@app.command("ground")
def ground_command(
    module_name: Annotated[str, typer.Option("--module", "-m", help="Python module to introspect live.")] = "marimo_export",
    symbol_path: Annotated[str, typer.Option("--symbol", "-s", help="Dot-separated symbol path.")] = "",
) -> None:
    """Zero-Blind-Trust live Python symbol introspection in the installed environment."""
    res = verify_live_python_symbol(module_name, symbol_path)
    console.print(Panel.fit(res.model_dump_json(indent=2), title=f"Live Symbol Introspection: {module_name}.{symbol_path}"))
    if not res.exists:
        raise typer.Exit(code=1)


def _dist_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


@app.command("models")
def models_command() -> None:
    """Inspect active runtime mode, optional [llm] config, and core Marimo versions."""
    cfg = NoucConfig()
    status = cfg.apply_llm_environment()

    tbl = Table(title="Nouc Studio Configuration")
    tbl.add_column("Setting", style="cyan")
    tbl.add_column("Value / Status", style="green")
    tbl.add_column("Notes", style="white")
    tbl.add_row("Runtime Mode", status["mode"], "Offline deterministic by default (NOUC_DEFAULT_LLM_MODEL)")
    tbl.add_row("Model ID", status["model"], "Optional [llm] extra required for non-offline models")
    tbl.add_row("Marimo Version", _dist_version("marimo"), "Core backend (>=0.26.1)")
    tbl.add_row("marimo-export Version", _dist_version("marimo-export"), "Host Protocol v1 multi-state recordings (>=0.3.0)")
    console.print(tbl)


@friction_app.command("log")
def friction_log_command(
    kind: Annotated[str, typer.Option("--kind", help="Event kind: 'irritant' or 'incident'.")],
    pattern: Annotated[str, typer.Option("--pattern", help="Short lowercase kebab-case pattern key.")],
    cause: Annotated[str, typer.Option("--cause", help="Root cause: environment, instruction, tooling, specification, execution.")],
    origin: Annotated[str, typer.Option("--origin", help="Who surfaced it: user, agent, or review.")],
    symptom: Annotated[str, typer.Option("--symptom", help="Observable failure or rework symptom.")],
    cost: Annotated[str, typer.Option("--cost", help="Measured cost (e.g. '1 rework pass', 'clipped UI card').")],
    evidence: Annotated[str, typer.Option("--evidence", help="Concrete file:line or command evidence.")] = "",
    recurrence_of: Annotated[str | None, typer.Option("--recurrence-of", help="Prior event_id if this is a recurrence.")] = None,
    project_dir: Annotated[Path, typer.Option("--project-dir", help="Project root directory.")] = Path("."),
) -> None:
    """Record one observable irritant or external incident into the untracked local journal."""
    try:
        event = log_friction_event(
            project_dir,
            kind=cast(FrictionKind, kind),
            pattern=pattern,
            cause=cast(FrictionCause, cause),
            origin=cast(FrictionOrigin, origin),
            symptom=symptom,
            cost=cost,
            evidence=evidence,
            recurrence_of=recurrence_of,
        )
    except ValueError as exc:
        console.print(f"Friction log rejected: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    console.print(f"Recorded {event.kind} {event.event_id} (pattern={event.pattern}, cause={event.cause}).", markup=False)


@friction_app.command("adapt")
def friction_adapt_command(
    event_id: Annotated[str, typer.Argument(help="Existing event_id (e.g. 2026-12-12-01).")],
    layer: Annotated[str, typer.Option("--layer", help="Adaptation layer: none, skill, instruction, check, code.")],
    status: Annotated[str, typer.Option("--status", help="Decision status: proposed, applied, or rejected.")],
    summary: Annotated[str, typer.Option("--summary", help="One-sentence summary of the adaptation or refusal.")],
    target_file: Annotated[str, typer.Option("--file", help="Modified or target file path.")] = "",
    project_dir: Annotated[Path, typer.Option("--project-dir", help="Project root directory.")] = Path("."),
) -> None:
    """Record an adaptation decision (external incidents cannot modify instructions or skills)."""
    try:
        decision = record_adaptation(
            project_dir,
            event_id=event_id,
            layer=cast(AdaptationLayer, layer),
            status=cast(AdaptationStatus, status),
            summary=summary,
            target_file=target_file,
        )
    except ValueError as exc:
        console.print(f"Adaptation rejected: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    console.print(
        f"Recorded adaptation for {decision.event_id}: layer={decision.layer} status={decision.status}.",
        markup=False,
    )


@friction_app.command("summary")
def friction_summary_command(
    project_dir: Annotated[Path, typer.Option("--project-dir", help="Project root directory.")] = Path("."),
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Exit with code 1 when recurring irritants still lack an executable check."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON summary.")] = False,
) -> None:
    """Summarize recurring irritants, patterns to promote to executable checks, and open/rejected proposals."""
    summary = summarize_friction(project_dir)
    if as_json:
        typer.echo(summary.model_dump_json(indent=2))
    else:
        tbl = Table(title="Workflow Friction Summary")
        tbl.add_column("Metric", style="cyan")
        tbl.add_column("Value")
        tbl.add_row("Total Events", str(summary.total_events))
        tbl.add_row("Irritants / Incidents", f"{summary.irritant_count} / {summary.incident_count}")
        tbl.add_row("Recurring Patterns", ", ".join(f"{k} (x{v})" for k, v in summary.recurring_patterns.items()) or "None")
        tbl.add_row("Promote to Executable Check", ", ".join(summary.promote_to_check) or "None")
        tbl.add_row("Ineffective Adaptations", "; ".join(summary.ineffective_adaptations) or "None")
        tbl.add_row("Open Proposals", str(len(summary.open_proposals)))
        tbl.add_row("Rejected Proposals", str(len(summary.rejected_proposals)))
        console.print(tbl)
        if strict and summary.promote_to_check:
            console.print(
                f"Strict check failed: recurring patterns require an executable check: {', '.join(summary.promote_to_check)}",
                markup=False,
            )
    if strict and summary.promote_to_check:
        raise typer.Exit(code=1)


@friction_app.command("audit-instructions")
def friction_audit_instructions_command(
    project_dir: Annotated[Path, typer.Option("--project-dir", help="Project root directory.")] = Path("."),
    max_lines: Annotated[int, typer.Option("--max-lines", min=20)] = DEFAULT_AGENTS_LINE_BUDGET,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON report.")] = False,
) -> None:
    """Audit always-loaded instruction line counts against the bloat budget."""
    report = audit_instruction_files(project_dir, max_always_loaded_lines=max_lines)
    if as_json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        tbl = Table(title=f"Instruction Budget Audit (max {max_lines} lines per always-loaded file)")
        tbl.add_column("File", style="cyan")
        tbl.add_column("Lines", justify="right")
        tbl.add_column("Always Loaded")
        tbl.add_column("Status")
        for item in report.files:
            status = "[red]OVER BUDGET[/red]" if item.over_budget else "[green]OK[/green]"
            tbl.add_row(item.path, str(item.lines), "yes" if item.always_loaded else "on-demand", status)
        console.print(tbl)
    if report.over_budget_files:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
