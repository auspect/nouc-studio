"""Tests for the strictly optional marimo-studio adapter and native Marimo 0.26+ runner."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nouc_studio.cli import app
from nouc_studio.notebook.runner import NotebookLaunchError, marimo_server_command
from nouc_studio.studio_adapter import check_studio_availability


def test_core_dependencies_do_not_require_marimo_studio() -> None:
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    deps = project["project"]["dependencies"]
    assert not any(dep.lower().startswith("marimo-studio") for dep in deps)
    assert not any(dep.lower().startswith("wigglystuff") for dep in deps)
    assert any(dep.lower().startswith("marimo>=") for dep in deps)
    assert any(dep.lower().startswith("marimo-export>=") for dep in deps)
    assert "marimo_studio" not in sys.modules


def test_studio_availability_reports_clear_guidance_when_uninstalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "marimo_studio" else object())
    status = check_studio_availability()
    assert status.installed is False
    assert status.marimo_version is not None
    assert "optional" in status.guidance.lower()
    assert "nouc run" in status.guidance
    assert "nouc export" in status.guidance


def test_cli_studio_command_exits_cleanly_when_optional_package_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "marimo_studio" else object())
    nb = tmp_path / "app.py"
    nb.write_text("# placeholder\n", encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(app, ["studio", str(nb)])
    assert res.exit_code == 1
    assert "optional" in res.output.lower()
    assert "nouc run" in res.output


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
