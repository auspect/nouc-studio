"""Native Marimo 0.26+ runner (zero marimo-studio build step or dependency)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


class NotebookLaunchError(RuntimeError):
    """Raised when a notebook path is missing or invalid."""


def validate_notebook_path(notebook: Path) -> Path:
    resolved = notebook.resolve()
    if not resolved.is_file() or resolved.suffix != ".py":
        raise NotebookLaunchError(
            f"Notebook not found or not a .py file: {resolved}. Build or pass an existing app.py."
        )
    return resolved


def marimo_server_command(
    notebook: Path,
    *,
    edit: bool = False,
    headless: bool = False,
    port: int | None = None,
    no_token: bool = False,
) -> list[str]:
    """Build the native Marimo 0.26+ command using the active Python interpreter."""
    resolved = validate_notebook_path(notebook)
    command = [
        sys.executable,
        "-m",
        "marimo",
        "edit" if edit else "run",
        str(resolved),
        "--no-sandbox",
    ]
    if edit:
        command.append("--watch")
    if headless:
        command.append("--headless")
    if no_token:
        command.append("--no-token")
    if port is not None:
        command.extend(["--port", str(port)])
    return command


def export_static_html(notebook: Path, output_html: Path) -> Path:
    """Export a single-file static HTML snapshot via native `marimo export html`."""
    resolved = validate_notebook_path(notebook)
    dest = output_html.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "MARIMO_SERVER_SKIP_UPDATE_CHECK": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "marimo",
            "export",
            "html",
            "--no-sandbox",
            "-f",
            str(resolved),
            "-o",
            str(dest),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
    )
    if proc.returncode != 0 or not dest.is_file():
        detail = (proc.stderr or proc.stdout).strip()[-600:]
        raise NotebookLaunchError(f"marimo export html failed (exit={proc.returncode}): {detail}")
    return dest
