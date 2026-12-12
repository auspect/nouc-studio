"""Unit tests for the project-local English workflow friction & adaptation loop."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nouc_studio.bootstrap import MANIFEST_PATH
from nouc_studio.cli import app
from nouc_studio.friction import (
    FRICTION_DIR_REL,
    FRICTION_JOURNAL_REL,
    audit_instruction_files,
    log_friction_event,
    record_adaptation,
    summarize_friction,
)


def test_friction_journal_stays_untracked_in_git_while_bootstrap_manifest_stays_tracked(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", str(tmp_path)], capture_output=True, check=True)
    (tmp_path / MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / MANIFEST_PATH).write_text("{}\n", encoding="utf-8")

    event = log_friction_event(
        tmp_path,
        kind="irritant",
        pattern="count-scaled-in-scenario",
        cause="tooling",
        origin="review",
        symptom="Count columns scaled by +10% under scenario shock.",
        cost="Required planner and notebook rework.",
        evidence="planner.py:164",
    )
    assert (tmp_path / FRICTION_JOURNAL_REL).is_file()
    assert (tmp_path / FRICTION_DIR_REL / ".gitignore").read_text(encoding="utf-8") == "*\n"

    status = subprocess.check_output(
        ["git", "-C", str(tmp_path), "status", "--short", "--untracked-files=all"],
        text=True,
    )
    assert MANIFEST_PATH in status
    assert "friction" not in status
    assert event.event_id.endswith("-01")


def test_incidents_cannot_modify_agent_instructions_or_skills(tmp_path: Path) -> None:
    inc = log_friction_event(
        tmp_path,
        kind="incident",
        pattern="pypi-timeout",
        cause="environment",
        origin="agent",
        symptom="Transient TLS timeout reaching package index.",
        cost="Retried uv sync once.",
    )
    with pytest.raises(ValueError, match="must never modify agent instructions or skills"):
        record_adaptation(
            tmp_path,
            event_id=inc.event_id,
            layer="instruction",
            status="applied",
            summary="Retry uv sync forever.",
        )
    with pytest.raises(ValueError, match="must never modify agent instructions or skills"):
        record_adaptation(
            tmp_path,
            event_id=inc.event_id,
            layer="skill",
            status="proposed",
            summary="Add network retry note to skill.",
        )
    # Logging layer='none' is allowed for an external incident
    none_dec = record_adaptation(
        tmp_path,
        event_id=inc.event_id,
        layer="none",
        status="applied",
        summary="External network outage; no workflow change.",
    )
    assert none_dec.layer == "none"

    # Environment cause logged as irritant is rejected too
    with pytest.raises(ValueError, match="kind='incident'"):
        log_friction_event(
            tmp_path,
            kind="irritant",
            pattern="network-down",
            cause="environment",
            origin="agent",
            symptom="No internet.",
            cost="Blocked.",
        )


def test_secret_patterns_are_rejected_before_writing_journal(tmp_path: Path) -> None:
    fake_token = "ghp_" + "0" * 24
    with pytest.raises(ValueError, match="credential or private-key"):
        log_friction_event(
            tmp_path,
            kind="irritant",
            pattern="bad-log",
            cause="execution",
            origin="agent",
            symptom=f"Leaked synthetic token {fake_token}",
            cost="Security risk.",
        )
    assert not (tmp_path / FRICTION_JOURNAL_REL).exists()


def test_recurrence_flags_promotion_to_check_and_detects_ineffective_prose(tmp_path: Path) -> None:
    first = log_friction_event(
        tmp_path,
        kind="irritant",
        pattern="clipped-stat-cards",
        cause="instruction",
        origin="review",
        symptom="4th stat card clipped at 1280px.",
        cost="Manual layout fix.",
    )
    record_adaptation(
        tmp_path,
        event_id=first.event_id,
        layer="instruction",
        status="applied",
        target_file="AGENTS.md",
        summary="Added prose note to check card width.",
    )
    second = log_friction_event(
        tmp_path,
        kind="irritant",
        pattern="clipped-stat-cards",
        cause="tooling",
        origin="review",
        symptom="4th stat card clipped again at 1280px.",
        cost="Second rework pass.",
        recurrence_of=first.event_id,
    )
    summary = summarize_friction(tmp_path)
    assert summary.recurring_patterns == {"clipped-stat-cards": 2}
    assert "clipped-stat-cards" in summary.promote_to_check
    assert len(summary.ineffective_adaptations) == 1
    assert second.event_id in summary.ineffective_adaptations[0]

    # Once promoted to an executable check, the pattern leaves promote_to_check
    record_adaptation(
        tmp_path,
        event_id=second.event_id,
        layer="check",
        status="applied",
        target_file="tests/test_browser_check.py",
        summary="Added element-level overflow check failing at 1280px.",
    )
    after = summarize_friction(tmp_path)
    assert "clipped-stat-cards" not in after.promote_to_check


def test_audit_instructions_enforces_line_budget_and_cli_roundtrip(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("\n".join(f"Line {i}" for i in range(95)) + "\n", encoding="utf-8")
    report = audit_instruction_files(tmp_path, max_always_loaded_lines=80)
    assert report.over_budget_files == ["AGENTS.md"]

    runner = CliRunner()
    audit_res = runner.invoke(app, ["friction", "audit-instructions", "--project-dir", str(tmp_path)])
    assert audit_res.exit_code == 1

    # Also verify CLI log + adapt + summary JSON roundtrip
    log_res = runner.invoke(
        app,
        [
            "friction", "log",
            "--project-dir", str(tmp_path),
            "--kind", "irritant",
            "--pattern", "tautological-check",
            "--cause", "tooling",
            "--origin", "review",
            "--symptom", "Assertion could never fail.",
            "--cost", "False confidence.",
        ],
    )
    assert log_res.exit_code == 0, log_res.output
    sum_res = runner.invoke(app, ["friction", "summary", "--project-dir", str(tmp_path), "--json"])
    assert sum_res.exit_code == 0, sum_res.output
    payload = json.loads(sum_res.output)
    assert payload["irritant_count"] == 1
