"""Tests confirming marimo-studio is retired and native Marimo 0.26+ runner commands work."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nouc_studio.cli import app
from nouc_studio.notebook.runner import NotebookLaunchError, marimo_server_command


def test_core_dependencies_retire_marimo_studio_and_wigglystuff() -> None:
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    deps = project["project"]["dependencies"]
    all_optional = [
        dep for group in project["project"].get("optional-dependencies", {}).values() for dep in group
    ]
    assert not any(dep.lower().startswith("marimo-studio") for dep in [*deps, *all_optional])
    assert not any(dep.lower().startswith("wigglystuff") for dep in [*deps, *all_optional])
    assert any(dep.lower().startswith("marimo>=") for dep in deps)
    assert any(dep.lower().startswith("marimo-export>=") for dep in deps)
    assert "marimo_studio" not in sys.modules


def test_studio_subcommand_is_retired_from_cli() -> None:
    runner = CliRunner()
    res = runner.invoke(app, ["studio"])
    assert res.exit_code != 0
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "run" in help_res.output
    assert "export" in help_res.output
    assert "check-browser" in help_res.output
    assert "friction" in help_res.output


def test_native_marimo_server_command_builds_expected_argv(tmp_path: Path) -> None:
    nb = tmp_path / "app.py"
    nb.write_text("import marimo\n", encoding="utf-8")

    run_cmd = marimo_server_command(nb, edit=False, headless=True, port=8765, no_token=True)
    assert run_cmd[:4] == [sys.executable, "-m", "marimo", "run"]
    assert "--headless" in run_cmd
    assert "--port" in run_cmd and "8765" in run_cmd
    assert "--no-token" in run_cmd
    assert "--watch" not in run_cmd

    edit_cmd = marimo_server_command(nb, edit=True, headless=False)
    assert edit_cmd[:4] == [sys.executable, "-m", "marimo", "edit"]
    assert "--watch" in edit_cmd

    with pytest.raises(NotebookLaunchError, match="not found"):
        marimo_server_command(tmp_path / "missing.py")
