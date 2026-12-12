"""Command-Line Interface (`nouc`) for Nouc Studio (Marimo 0.26+ & marimo-export 0.3+)."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from nouc_studio.config import NoucConfig
from nouc_studio.export.recorder import (
    record_notebook_states,
    verify_recording,
)
from nouc_studio.notebook.runner import (
    NotebookLaunchError,
    export_static_html,
    marimo_server_command,
)
from nouc_studio.pipeline.runner import AnalysisPipeline, EmptyIngestionError
from nouc_studio.studio_adapter import check_studio_availability, prepare_optional_studio
from nouc_studio.verification.gate import VerificationGate
from nouc_studio.verification.introspection import verify_live_python_symbol

app = typer.Typer(
    name="nouc",
    help="Nouc Studio: Auditable analysis & evidence compiler on Marimo 0.26+ with marimo-export.",
    no_args_is_help=True,
)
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
    run_mak: Annotated[bool, typer.Option("--mak", help="Run external `mak verifier` when available.")] = False,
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
                allow_demo_fallback=allow_demo_fallback,
                run_ty=run_ty,
                run_mak=run_mak,
                export_recording=export,
                render_offline_html=offline_html,
                on_stage=lambda stage_id, label: status.update(f"[cyan]{stage_id}[/cyan]: {label}"),
            )
    except (EmptyIngestionError, RuntimeError, ValueError) as exc:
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
        f"- Notebook: [cyan]{report.notebook_bundle.notebook_path}[/cyan]",
        f"- Lineage DAG ({report.lineage_node_count} nodes, {report.lineage_edge_count} edges): [cyan]{report.notebook_bundle.lineage_json_path}[/cyan]",
        f"- Run App (Marimo 0.26+): [bold yellow]{report.notebook_bundle.launch_run_command}[/bold yellow]",
        f"- Edit / Pair: [bold yellow]{report.notebook_bundle.launch_edit_command}[/bold yellow]",
        f"- Lightweight Recording: [bold yellow]{report.notebook_bundle.export_recording_command}[/bold yellow]",
    ]
    if report.recording_report is not None:
        lines.append(
            f"- Verified Recording ({len(report.recording_report.states)} states, "
            f"{report.recording_report.total_bytes} B): [cyan]{report.recording_report.output_dir}[/cyan]"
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
    run_mak: Annotated[bool, typer.Option("--mak", help="Run external `mak verifier` when on PATH.")] = False,
    recording: Annotated[Path | None, typer.Option("--recording", help="Also verify a marimo-export recording directory.")] = None,
) -> None:
    """Run deterministic checks: marimo check --strict, isolated marimo export session, ruff, optional ty/mak/recording."""
    cfg = NoucConfig()
    gate = VerificationGate(cwd=cfg.project_root, monty_timeout_secs=cfg.monty_timeout_ms / 1000.0)
    report = gate.verify_notebook(
        notebook,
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


@app.command("models")
def models_command() -> None:
    """Inspect active runtime mode, optional [llm] config, and bundled agent files."""
    cfg = NoucConfig()
    status = cfg.apply_llm_environment()
    studio_status = check_studio_availability()

    tbl = Table(title="Nouc Studio Configuration")
    tbl.add_column("Setting", style="cyan")
    tbl.add_column("Value / Status", style="green")
    tbl.add_column("Notes", style="white")
    tbl.add_row("Runtime Mode", status["mode"], "Offline deterministic by default (NOUC_DEFAULT_LLM_MODEL)")
    tbl.add_row("Model ID", status["model"], "Optional [llm] extra required for non-offline models")
    tbl.add_row("Marimo Version", studio_status.marimo_version or "unknown", "Core backend (>=0.26.1)")
    tbl.add_row(
        "Optional marimo-studio",
        f"installed ({studio_status.studio_version})" if studio_status.installed else "not installed (optional)",
        "Never required by core; decoupled from Marimo 0.26+",
    )
    console.print(tbl)


@app.command("studio")
def studio_command(
    notebook: Annotated[Path, typer.Argument(help="Notebook path (default app.py).")] = Path("app.py"),
    edit: Annotated[bool, typer.Option("--edit", help="Build development views and open editor.")] = False,
    check: Annotated[bool, typer.Option("--check", help="Validate Studio views without starting a server.")] = False,
    runtime_timeout: Annotated[float, typer.Option("--runtime-timeout", min=1)] = 60.0,
) -> None:
    """Optional `marimo-studio` adapter (never required; reports compatibility when not installed)."""
    status = check_studio_availability()
    if not status.installed:
        console.print(status.guidance, markup=False)
        raise typer.Exit(code=1)
    try:
        results = asyncio.run(
            prepare_optional_studio(notebook, edit=edit, check_runtime=check, runtime_timeout=runtime_timeout)
        )
    except RuntimeError as exc:
        console.print(f"Optional Studio stopped: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    for item in results:
        console.print(f"View {item['view']} ({item['profile']}): ok={item['ok']} rev={item['revision'][:12]}", markup=False)
    if check:
        return
    command = marimo_server_command(notebook, edit=edit)
    proc = subprocess.run(command, check=False)
    raise typer.Exit(code=proc.returncode)


if __name__ == "__main__":
    app()
