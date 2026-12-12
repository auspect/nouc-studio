"""Deterministic verification gate for Marimo 0.26+ notebooks, Monty invariants, and recordings.

Replaces ad-hoc AST parsing and in-process module imports with official Marimo
checks (`marimo check --strict --format json`, isolated `marimo export session`),
Ruff/Ty static checks, real Pydantic Monty assertions, optional `mak verifier`
(marimo-agent-kit), and optional `marimo-export` recording verification.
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
    MONTY_ASSERTIONS = "monty_assertions"
    MAK_VERIFIER = "mak_verifier"
    RECORDING_VERIFY = "recording_verify"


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


class VerificationGate:
    """Executes Marimo 0.26+ native checks, Ruff/Ty, Monty assertions, and optional mak/recording gates."""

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

    def run_mak_verifier(self, notebook_path: Path, *, mak_executable: str | None = None) -> GateCheckResult:
        """Run external `mak verifier --sans-execution --json` when marimo-agent-kit is installed."""
        exe = mak_executable or shutil.which("mak")
        if not exe:
            return GateCheckResult(
                stage=VerificationStage.MAK_VERIFIER,
                passed=True,
                skipped=True,
                command_or_target="mak verifier (not installed on PATH)",
                diagnostics=["Skipped: `mak` (marimo-agent-kit) not found on PATH."],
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

    def run_monty_assertions(
        self,
        assertions: list[tuple[str, dict[str, Any]]] | list[str],
    ) -> tuple[GateCheckResult, list[MontyExecutionResult]]:
        """Evaluate real domain or metric assertions inside Pydantic Monty's Rust sandbox."""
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
        run_ty: bool = False,
        run_session: bool = True,
        run_mak: bool = False,
        recording_dir: Path | None = None,
    ) -> VerificationSuiteReport:
        """Run the unified deterministic verification gate on a Marimo 0.26+ notebook."""
        checks: list[GateCheckResult] = [
            self.run_marimo_check(notebook_path),
            self.run_ruff_check(notebook_path),
        ]
        if run_session:
            checks.append(self.run_marimo_session_execution(notebook_path))
        if run_ty:
            checks.append(self.run_ty_check(notebook_path))
        if run_mak:
            checks.append(self.run_mak_verifier(notebook_path))

        monty_results: list[MontyExecutionResult] = []
        if monty_assertions:
            monty_check, monty_results = self.run_monty_assertions(monty_assertions)
            checks.append(monty_check)

        if recording_dir is not None:
            checks.append(self.run_recording_verify(recording_dir))

        return VerificationSuiteReport(
            target_path=str(notebook_path),
            all_passed=all(c.passed for c in checks),
            checks=checks,
            monty_results=monty_results,
        )
