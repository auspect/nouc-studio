"""Deterministic verification gate for Marimo 0.26+ notebooks, numeric oracles, and recordings.

Checks:
- `marimo check --strict --format json`
- Isolated `marimo export session` execution
- Ruff / optional Ty static checks
- Independent numeric oracle: recomputes baseline metrics directly from `data/*.parquet`
  and verifies caller-supplied acceptance expectations (`AcceptanceCheck` / `--checks`)
  inside Pydantic Monty's Rust sandbox (never tautological range self-checks)
- Explicit `mak verifier` (fails when `--mak` is requested and `mak` is missing)
- Optional `marimo-export` SHA-256 recording verification
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

import polars as pl
from pydantic import BaseModel, Field

from nouc_studio.verification.monty_sandbox import MontyExecutionResult, MontySandboxRunner

COMMAND_TIMEOUT_SECONDS = 300.0
_CLOCK_MARGIN_SECONDS = 1.0


class VerificationStage(StrEnum):
    """Discrete deterministic verification stages."""

    MARIMO_CHECK = "marimo_check"
    MARIMO_SESSION = "marimo_session"
    RUFF_LINT = "ruff_lint"
    TY_TYPECHECK = "ty_typecheck"
    NUMERIC_ORACLE = "numeric_oracle"
    MONTY_ASSERTIONS = "monty_assertions"
    MAK_VERIFIER = "mak_verifier"
    RECORDING_VERIFY = "recording_verify"


class AcceptanceCheck(BaseModel):
    """An independently computed expected figure checked during `nouc build` and `nouc verify`."""

    expected: float = Field(description="Expected numeric value computed independently of the pipeline.")
    metric_id: str | None = Field(default=None, description="Exact metric node_id to match.")
    label_contains: str | None = Field(
        default=None,
        description="Case-insensitive substring of metric label when metric_id is not fixed.",
    )
    tolerance: float = Field(default=1e-2, ge=0.0, description="Maximum allowed absolute difference.")
    state: str = Field(
        default="baseline",
        description="Target state: 'baseline' (checked against lineage_traces.json) or a recorded state alias.",
    )
    description: str = Field(default="", description="Human-readable rationale from the business brief.")


def load_acceptance_checks(path: Path) -> list[AcceptanceCheck]:
    """Load acceptance checks from a JSON file (`list` or `{\"checks\": [...]}`)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("checks", []) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError(f"Expected a JSON list or {{\"checks\": [...]}} in {path}")
    return [AcceptanceCheck.model_validate(item) for item in items]


class GateCheckResult(BaseModel):
    """Single verification stage result."""

    stage: VerificationStage
    passed: bool
    skipped: bool = False
    command_or_target: str
    duration_ms: float = 0.0
    diagnostics: list[str] = Field(default_factory=list)


class VerificationSuiteReport(BaseModel):
    """Aggregated report across all verification stages."""

    target_path: str
    all_passed: bool
    checks: list[GateCheckResult] = Field(default_factory=list)
    monty_results: list[MontyExecutionResult] = Field(default_factory=list)


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["MARIMO_SERVER_SKIP_UPDATE_CHECK"] = "1"
    return env


def _resolve_recording_dir(
    notebook_path: Path,
    recording_dir: Path | None,
    *,
    auto_detect: bool,
) -> Path | None:
    """Resolve an explicit recording path or auto-detect a sibling `recording/recording.json`."""
    if recording_dir is not None:
        return recording_dir
    if not auto_detect:
        return None
    sibling = notebook_path.resolve().parent / "recording"
    if (sibling / "recording.json").is_file():
        return sibling
    return None


def _match_metric(metrics: list[dict[str, Any]], check: AcceptanceCheck) -> dict[str, Any] | None:
    if check.metric_id:
        for item in metrics:
            if item.get("metric_id") == check.metric_id:
                return item
    if check.label_contains:
        needle = check.label_contains.lower()
        for item in metrics:
            if needle in str(item.get("label", "")).lower():
                return item
    return None


class VerificationGate:
    """Executes Marimo 0.26+ native checks, numeric oracles, Ruff/Ty, Monty, mak, and recording gates."""

    def __init__(
        self,
        cwd: Path | None = None,
        *,
        command_timeout: float = COMMAND_TIMEOUT_SECONDS,
        monty_timeout_secs: float = 2.0,
    ) -> None:
        self.cwd = cwd or Path.cwd()
        self.command_timeout = command_timeout
        self.monty = MontySandboxRunner(max_duration_secs=monty_timeout_secs)

    def _run_command(
        self,
        cmd: list[str],
        *,
        cwd: Path | None = None,
    ) -> tuple[int | None, str, str, float]:
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd or self.cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=self.command_timeout,
                env=_clean_env(),
            )
            dt = round((time.perf_counter() - t0) * 1000.0, 2)
            return proc.returncode, proc.stdout, proc.stderr, dt
        except subprocess.TimeoutExpired:
            dt = round((time.perf_counter() - t0) * 1000.0, 2)
            return None, "", f"Command timeout after {self.command_timeout:g}s: {' '.join(cmd)}", dt

    def run_marimo_check(self, notebook_path: Path) -> GateCheckResult:
        """Run `marimo check --strict --format json` against the installed Marimo 0.26+ CLI."""
        cmd = [sys.executable, "-m", "marimo", "check", "--strict", "--format", "json", str(notebook_path)]
        rc, stdout, stderr, dt = self._run_command(cmd)
        diagnostics: list[str] = []
        if rc is None:
            diagnostics.append(stderr)
        else:
            parsed: dict[str, Any] | None = None
            if "{" in stdout:
                try:
                    parsed = json.loads(stdout[stdout.index("{") :])
                except ValueError:
                    parsed = None
            if parsed is not None:
                for issue in parsed.get("issues", []):
                    if issue.get("type") == "diagnostic":
                        code = issue.get("code", "M?")
                        sev = issue.get("severity", "error")
                        line = issue.get("line")
                        msg = issue.get("message", "")
                        loc = f"L{line}" if line else "notebook"
                        diagnostics.append(f"[{sev}/{code} {loc}] {msg}")
            if rc != 0 and not diagnostics:
                diagnostics = [
                    line for line in (stdout + "\n" + stderr).splitlines() if line.strip()
                ][:10] or [f"marimo check exited with code {rc}"]
        return GateCheckResult(
            stage=VerificationStage.MARIMO_CHECK,
            passed=rc == 0 and len(diagnostics) == 0,
            command_or_target=" ".join(cmd),
            duration_ms=dt,
            diagnostics=diagnostics,
        )

    def run_marimo_session_execution(self, notebook_path: Path) -> GateCheckResult:
        """Execute every cell in an isolated process via `marimo export session` and inspect cell errors."""
        resolved = notebook_path.resolve()
        cmd = [
            sys.executable,
            "-m",
            "marimo",
            "export",
            "session",
            "--force-overwrite",
            "--no-sandbox",
            resolved.name,
        ]
        started = time.time()
        rc, stdout, stderr, dt = self._run_command(cmd, cwd=resolved.parent)
        session_file = resolved.parent / "__marimo__" / "session" / f"{resolved.name}.json"
        diagnostics: list[str] = []

        if rc is None:
            diagnostics.append(stderr)
        elif not session_file.exists() or session_file.stat().st_mtime < started - _CLOCK_MARGIN_SECONDS:
            tail = (stderr or stdout).strip()[-600:]
            diagnostics.append(tail or f"marimo export session produced no snapshot (exit={rc}).")
        else:
            try:
                payload = json.loads(session_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                diagnostics.append(f"Failed to parse session snapshot: {exc}")
            else:
                cells = payload.get("cells", [])
                if not cells:
                    diagnostics.append("Session snapshot contains 0 cells.")
                for cell in cells:
                    cell_id = cell.get("id", "unknown")
                    for output in cell.get("outputs", []):
                        if output.get("type") == "error":
                            evalue = (output.get("evalue") or output.get("ename") or "CellError").strip()
                            if evalue.startswith("An ancestor raised an exception"):
                                continue
                            diagnostics.append(f"Cell[{cell_id}]: {evalue}")
            if rc != 0 and not diagnostics:
                diagnostics.append((stderr or stdout).strip()[-600:] or f"marimo export session exited {rc}")

        return GateCheckResult(
            stage=VerificationStage.MARIMO_SESSION,
            passed=rc == 0 and len(diagnostics) == 0,
            command_or_target=" ".join(cmd),
            duration_ms=dt,
            diagnostics=diagnostics,
        )

    def run_ruff_check(self, target: Path) -> GateCheckResult:
        cmd = [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "E,F,I,UP,B,SIM",
            "--ignore",
            "E501,B018",
            str(target),
        ]
        rc, stdout, stderr, dt = self._run_command(cmd)
        diagnostics = (
            [line for line in (stdout + "\n" + stderr).splitlines() if line.strip()]
            if rc != 0
            else []
        )
        return GateCheckResult(
            stage=VerificationStage.RUFF_LINT,
            passed=rc == 0,
            command_or_target=" ".join(cmd),
            duration_ms=dt,
            diagnostics=diagnostics,
        )

    def run_ty_check(self, target: Path) -> GateCheckResult:
        cmd = [sys.executable, "-m", "ty", "check", str(target)]
        rc, stdout, stderr, dt = self._run_command(cmd)
        diagnostics = (
            [line for line in (stdout + "\n" + stderr).splitlines() if line.strip()]
            if rc != 0
            else []
        )
        return GateCheckResult(
            stage=VerificationStage.TY_TYPECHECK,
            passed=rc == 0,
            command_or_target=" ".join(cmd),
            duration_ms=dt,
            diagnostics=diagnostics,
        )

    def run_mak_verifier(
        self,
        notebook_path: Path,
        *,
        mak_executable: str | None = None,
        require_installed: bool = True,
    ) -> GateCheckResult:
        """Run external `mak verifier --sans-execution --json`.

        When explicitly requested (`require_installed=True`, default), a missing
        `mak` executable fails the gate instead of silently returning exit 0.
        """
        exe = mak_executable or shutil.which("mak")
        if not exe:
            return GateCheckResult(
                stage=VerificationStage.MAK_VERIFIER,
                passed=not require_installed,
                skipped=not require_installed,
                command_or_target="mak verifier (not installed on PATH)",
                diagnostics=[
                    "`mak` (marimo-agent-kit) was explicitly requested via --mak, "
                    "but no `mak` executable was found on PATH."
                ],
            )
        cmd = [exe, "verifier", "--sans-execution", "--json", str(notebook_path)]
        rc, stdout, stderr, dt = self._run_command(cmd)
        diagnostics: list[str] = []
        if rc is None:
            diagnostics.append(stderr)
        elif "{" in stdout:
            try:
                raw = json.loads(stdout[stdout.index("[") if "[" in stdout[:5] else stdout.index("{") :])
                item = raw[0] if isinstance(raw, list) and raw else raw
                for diag in item.get("diagnostics", []):
                    if diag.get("gravite") in ("erreur", "avertissement"):
                        diagnostics.append(
                            f"[{diag['gravite']}/{diag['code']}] {diag.get('etiquette', '')}: {diag.get('message', '')}"
                        )
            except (ValueError, KeyError, TypeError):
                if rc != 0:
                    diagnostics.append((stderr or stdout).strip()[-400:])
        elif rc != 0:
            diagnostics.append((stderr or stdout).strip()[-400:] or f"mak verifier exited {rc}")
        return GateCheckResult(
            stage=VerificationStage.MAK_VERIFIER,
            passed=rc == 0 and len(diagnostics) == 0,
            command_or_target=" ".join(cmd),
            duration_ms=dt,
            diagnostics=diagnostics,
        )

    def run_numeric_oracle(
        self,
        notebook_path: Path,
        *,
        acceptance_checks: list[AcceptanceCheck] | None = None,
        recording_dir: Path | None = None,
    ) -> tuple[GateCheckResult, list[MontyExecutionResult]]:
        """Independently recompute baseline metrics from `data/*.parquet` and verify acceptance expectations.

        1. Reads `data/*.parquet` directly and cross-checks every tabular metric recorded in
           `evidence/lineage_traces.json` via Monty (`abs(recomputed - recorded) <= tol`).
        2. Evaluates all supplied acceptance checks (or `evidence/acceptance_checks.json` if present)
           against baseline traces and/or verified `marimo-export` recording states.
        """
        t0 = time.perf_counter()
        nb_dir = notebook_path.resolve().parent
        data_dir = nb_dir / "data"
        evidence_dir = nb_dir / "evidence"
        traces_file = evidence_dir / "lineage_traces.json"
        default_checks_file = evidence_dir / "acceptance_checks.json"

        checks_to_run: list[AcceptanceCheck] = list(acceptance_checks or [])
        if not checks_to_run and default_checks_file.is_file():
            try:
                checks_to_run = load_acceptance_checks(default_checks_file)
            except (OSError, ValueError) as exc:
                dt = round((time.perf_counter() - t0) * 1000.0, 2)
                return (
                    GateCheckResult(
                        stage=VerificationStage.NUMERIC_ORACLE,
                        passed=False,
                        command_or_target=str(default_checks_file),
                        duration_ms=dt,
                        diagnostics=[f"Invalid acceptance checks file: {exc}"],
                    ),
                    [],
                )

        diagnostics: list[str] = []
        monty_results: list[MontyExecutionResult] = []
        checked_count = 0

        baseline_metrics: list[dict[str, Any]] = []
        if traces_file.is_file():
            try:
                traces = json.loads(traces_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                diagnostics.append(f"Failed to read {traces_file.name}: {exc}")
                traces = []

            table_cache: dict[str, pl.DataFrame] = {}
            for trace in traces:
                metric = trace.get("metric_node") or {}
                metric_id = str(metric.get("node_id", ""))
                label = str(metric.get("label", ""))
                recorded = metric.get("value_preview")
                meta = metric.get("metadata") or {}
                baseline_metrics.append(
                    {"metric_id": metric_id, "label": label, "value": recorded}
                )

                table_id = meta.get("table_id")
                column_name = meta.get("column_name")
                aggregation = meta.get("aggregation")
                if (
                    not isinstance(recorded, (int, float))
                    or isinstance(recorded, bool)
                    or not isinstance(table_id, str)
                    or not isinstance(aggregation, str)
                ):
                    continue

                pq_path = data_dir / f"{table_id}.parquet"
                if not pq_path.is_file():
                    continue
                if table_id not in table_cache:
                    table_cache[table_id] = pl.read_parquet(pq_path)
                df = table_cache[table_id]

                recomputed: float | None = None
                if aggregation == "count" and column_name == "*":
                    recomputed = float(df.height)
                elif isinstance(column_name, str) and column_name in df.columns:
                    col_series = df[column_name].drop_nulls()
                    if aggregation == "sum":
                        val = col_series.sum()
                        recomputed = round(float(val), 4) if isinstance(val, (int, float)) else 0.0
                    elif aggregation == "mean" and col_series.len() > 0:
                        val = col_series.mean()
                        recomputed = round(float(val), 4) if isinstance(val, (int, float)) else 0.0

                if recomputed is not None:
                    res = self.monty.run_snippet(
                        "abs(recorded - recomputed) <= tol",
                        inputs={
                            "recorded": float(recorded),
                            "recomputed": float(recomputed),
                            "tol": 1e-2,
                        },
                    )
                    monty_results.append(res)
                    checked_count += 1
                    if not res.succeeded or res.return_value is not True:
                        diagnostics.append(
                            f"Parquet recomputation mismatch for {metric_id}: "
                            f"recorded={recorded}, recomputed={recomputed}."
                        )

        state_metrics_cache: dict[str, list[dict[str, Any]]] = {"baseline": baseline_metrics}
        if checks_to_run:
            from nouc_studio.export.recorder import read_recording_state

            for chk in checks_to_run:
                state_name = chk.state
                if state_name not in state_metrics_cache:
                    if recording_dir is None or not recording_dir.exists():
                        diagnostics.append(
                            f"Acceptance check for state '{state_name}' requires --recording <dir>."
                        )
                        continue
                    try:
                        state_data = read_recording_state(recording_dir, state_name)
                        raw_summary = state_data.get("metrics_summary") or {}
                        state_metrics_cache[state_name] = list(raw_summary.get("metrics") or [])
                    except Exception as exc:
                        diagnostics.append(f"Failed to read recorded state '{state_name}': {exc}")
                        continue

                matched = _match_metric(state_metrics_cache[state_name], chk)
                target_desc = chk.metric_id or chk.label_contains or "unspecified"
                if matched is None:
                    diagnostics.append(
                        f"Acceptance check target '{target_desc}' not found in state '{state_name}'."
                    )
                    continue
                observed = matched.get("value")
                if not isinstance(observed, (int, float)) or isinstance(observed, bool):
                    diagnostics.append(
                        f"Acceptance check target '{target_desc}' in state '{state_name}' is non-numeric ({observed!r})."
                    )
                    continue

                res = self.monty.run_snippet(
                    "abs(observed - expected) <= tol",
                    inputs={
                        "observed": float(observed),
                        "expected": float(chk.expected),
                        "tol": float(chk.tolerance),
                    },
                )
                monty_results.append(res)
                checked_count += 1
                if not res.succeeded or res.return_value is not True:
                    diagnostics.append(
                        f"Acceptance check failed [{state_name}/{target_desc}]: "
                        f"observed={observed}, expected={chk.expected} (tol={chk.tolerance})."
                    )

        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        if checked_count == 0 and not diagnostics:
            return (
                GateCheckResult(
                    stage=VerificationStage.NUMERIC_ORACLE,
                    passed=True,
                    skipped=True,
                    command_or_target="numeric_oracle (no parquet/evidence or acceptance checks found)",
                    duration_ms=dt,
                    diagnostics=["Skipped: no evidence traces or acceptance checks alongside notebook."],
                ),
                monty_results,
            )

        return (
            GateCheckResult(
                stage=VerificationStage.NUMERIC_ORACLE,
                passed=len(diagnostics) == 0,
                command_or_target=f"independent parquet recomputation + {len(checks_to_run)} acceptance checks ({checked_count} Monty checks)",
                duration_ms=dt,
                diagnostics=diagnostics,
            ),
            monty_results,
        )

    def run_monty_assertions(
        self,
        assertions: list[tuple[str, dict[str, Any]]] | list[str],
    ) -> tuple[GateCheckResult, list[MontyExecutionResult]]:
        """Evaluate caller-supplied domain or metric assertions inside Pydantic Monty's Rust sandbox."""
        t0 = time.perf_counter()
        results: list[MontyExecutionResult] = []
        diagnostics: list[str] = []
        for entry in assertions:
            snippet, inputs = entry if isinstance(entry, tuple) else (entry, {})
            res = self.monty.run_snippet(snippet, inputs=inputs)
            results.append(res)
            if not res.succeeded:
                diagnostics.append(f"MontyError({snippet!r}): {res.error_type}: {res.error_message}")
            elif res.return_value is not True:
                diagnostics.append(f"MontyAssertionFailed({snippet!r}): returned {res.return_value!r}, expected True")
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        return (
            GateCheckResult(
                stage=VerificationStage.MONTY_ASSERTIONS,
                passed=len(diagnostics) == 0,
                command_or_target=f"pydantic-monty ({len(assertions)} assertions)",
                duration_ms=dt,
                diagnostics=diagnostics,
            ),
            results,
        )

    def run_recording_verify(self, recording_dir: Path) -> GateCheckResult:
        """Verify SHA-256 content digests of a `marimo-export` Recording v1 directory."""
        from nouc_studio.export.recorder import verify_recording

        t0 = time.perf_counter()
        ok, detail = verify_recording(recording_dir)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        return GateCheckResult(
            stage=VerificationStage.RECORDING_VERIFY,
            passed=ok,
            command_or_target=f"marimo_export.open_recording({recording_dir.name}).verify()",
            duration_ms=dt,
            diagnostics=[] if ok else [detail],
        )

    def verify_notebook(
        self,
        notebook_path: Path,
        *,
        monty_assertions: list[tuple[str, dict[str, Any]]] | list[str] | None = None,
        acceptance_checks: list[AcceptanceCheck] | None = None,
        run_ty: bool = False,
        run_session: bool = True,
        run_mak: bool = False,
        recording_dir: Path | None = None,
        auto_detect_recording: bool = True,
    ) -> VerificationSuiteReport:
        """Run the unified deterministic verification gate on a Marimo 0.26+ notebook.

        When ``recording_dir`` is omitted and ``auto_detect_recording=True``, a sibling
        ``recording/recording.json`` directory alongside ``notebook_path`` is automatically
        picked up so scenario acceptance checks and SHA-256 recording digests are verified.
        """
        effective_recording = _resolve_recording_dir(
            notebook_path,
            recording_dir,
            auto_detect=auto_detect_recording,
        )
        checks: list[GateCheckResult] = [
            self.run_marimo_check(notebook_path),
            self.run_ruff_check(notebook_path),
        ]
        if run_session:
            checks.append(self.run_marimo_session_execution(notebook_path))
        if run_ty:
            checks.append(self.run_ty_check(notebook_path))
        if run_mak:
            checks.append(self.run_mak_verifier(notebook_path, require_installed=True))

        monty_results: list[MontyExecutionResult] = []
        oracle_check, oracle_monty = self.run_numeric_oracle(
            notebook_path,
            acceptance_checks=acceptance_checks,
            recording_dir=effective_recording,
        )
        if not oracle_check.skipped or acceptance_checks:
            checks.append(oracle_check)
            monty_results.extend(oracle_monty)

        if monty_assertions:
            monty_check, extra_monty = self.run_monty_assertions(monty_assertions)
            checks.append(monty_check)
            monty_results.extend(extra_monty)

        if effective_recording is not None:
            checks.append(self.run_recording_verify(effective_recording))

        return VerificationSuiteReport(
            target_path=str(notebook_path),
            all_passed=all(c.passed for c in checks),
            checks=checks,
            monty_results=monty_results,
        )
