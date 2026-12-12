"""Unit tests for VerificationGate (Marimo 0.26+), Monty Sandbox, Pointblank QA, disclosure, and introspection."""

import json
import shutil
import subprocess
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from nouc_studio.cli import app as cli_app
from nouc_studio.config import NoucConfig
from nouc_studio.graph import (
    GraphNode,
    LineageGraphEngine,
    NodeKind,
    SourceCoordinates,
    UncertaintyProfile,
)
from nouc_studio.pipeline import AnalysisPipeline
from nouc_studio.verification import (
    AcceptanceCheck,
    MontySandboxRunner,
    VerificationGate,
    VerificationStage,
    audit_explanation_disclosure,
    run_pointblank_validation,
    verify_live_python_symbol,
)


def test_live_symbol_introspection_and_typed_dict() -> None:
    res_pb = verify_live_python_symbol("pointblank", "Validate")
    assert res_pb.exists
    assert res_pb.signature is not None
    assert res_pb.package_version is not None

    res_mx = verify_live_python_symbol("marimo_export", "record_notebook")
    assert res_mx.exists
    assert res_mx.package_version is not None

    res_td = verify_live_python_symbol("pydantic_monty", "ResourceLimits")
    assert res_td.exists
    assert res_td.kind == "TypedDict"
    assert "max_memory" in res_td.typed_dict_keys

    res_missing = verify_live_python_symbol("polars", "DataFrame.non_existent_method_xyz")
    assert not res_missing.exists


def test_monty_sandbox_runner_and_real_assertions() -> None:
    runner = MontySandboxRunner()
    res = runner.run_snippet(
        "round((rev - cost) / rev * 100.0, 2)",
        inputs={"rev": 200.0, "cost": 50.0},
    )
    assert res.succeeded
    assert res.return_value == 75.0

    gate = VerificationGate()
    ok_check, _ = gate.run_monty_assertions([("low <= val <= high", {"low": 90.0, "val": 100.0, "high": 110.0})])
    assert ok_check.passed

    bad_check, _ = gate.run_monty_assertions([("low <= val <= high", {"low": 90.0, "val": 150.0, "high": 110.0})])
    assert not bad_check.passed
    assert any("MontyAssertionFailed" in d for d in bad_check.diagnostics)


def test_pointblank_validation_registers_qa_node() -> None:
    df = pl.DataFrame({"region": ["EU", "US", "APAC"], "sales": [150.0, 240.0, 110.0]})
    graph = LineageGraphEngine()
    pb_rep = run_pointblank_validation(df, table_id="regional_sales", graph=graph, positive_columns=["sales"])
    assert pb_rep.all_passed
    assert pb_rep.mean_pass_rate == 1.0
    assert graph.has_node("val_pb_regional_sales")


def test_marimo_check_and_isolated_session_detect_broken_notebooks(tmp_path: Path) -> None:
    gate = VerificationGate(cwd=tmp_path)

    dup_nb = tmp_path / "dup.py"
    dup_nb.write_text(
        "import marimo\napp = marimo.App()\n"
        "@app.cell\ndef c1():\n    x = 1\n    return (x,)\n"
        "@app.cell\ndef c2():\n    x = 2\n    return (x,)\n",
        encoding="utf-8",
    )
    dup_res = gate.run_marimo_check(dup_nb)
    assert not dup_res.passed
    assert dup_res.diagnostics

    crash_nb = tmp_path / "crash.py"
    crash_nb.write_text(
        "import marimo\napp = marimo.App()\n"
        "@app.cell\ndef broken():\n    val = 1 / 0\n    return (val,)\n",
        encoding="utf-8",
    )
    sess_res = gate.run_marimo_session_execution(crash_nb)
    assert not sess_res.passed
    assert any("division by zero" in d.lower() for d in sess_res.diagnostics)


def test_disclosure_audit_catches_omitted_value_and_uncertainty() -> None:
    engine = LineageGraphEngine()
    engine.add_node(
        GraphNode(
            node_id="src_1",
            kind=NodeKind.SOURCE_FILE,
            label="sales.csv",
            coordinates=SourceCoordinates(file_path="sales.csv", file_hash_sha256="a" * 64),
        )
    )
    engine.add_node(
        GraphNode(
            node_id="m_1",
            kind=NodeKind.METRIC,
            label="Total Sales",
            value_preview=1234.5,
            unit="USD",
            uncertainty=UncertaintyProfile(epistemic_uncertainty_pct=2.0),
        )
    )
    from nouc_studio.graph.models import EdgeKind

    engine.add_edge("src_1", "m_1", EdgeKind.COMPUTES)
    trace = engine.trace_metric_lineage("m_1")

    assert audit_explanation_disclosure(trace).passed
    bad = audit_explanation_disclosure(trace, explanation_text="Everything looks good.")
    assert not bad.passed
    assert len(bad.findings) >= 2


@pytest.mark.parametrize("check", ["run_ruff_check", "run_ty_check", "run_marimo_check"])
def test_verification_subprocess_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check: str,
) -> None:
    gate = VerificationGate(cwd=tmp_path, command_timeout=1.5)
    notebook = tmp_path / "app.py"
    notebook.write_text("import marimo\napp = marimo.App()\n", encoding="utf-8")

    def timeout(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs["timeout"] == 1.5
        raise subprocess.TimeoutExpired(cmd, 1.5)

    monkeypatch.setattr(subprocess, "run", timeout)
    result = getattr(gate, check)(notebook)
    assert not result.passed
    assert any("timeout" in d.lower() for d in result.diagnostics)


def test_numeric_oracle_fails_when_lineage_trace_is_tampered(tmp_path: Path) -> None:
    """Tampering recorded metric values fails independent Parquet recomputation."""
    csv_path = tmp_path / "rev.csv"
    csv_path.write_text("region,revenue\nNorth,100.0\nSouth,200.0\n", encoding="utf-8")
    out_dir = tmp_path / "built"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(user_need="Check revenue", input_paths=[csv_path], output_dir=out_dir)
    assert report.all_passed

    # Tamper recorded revenue total in evidence/lineage_traces.json (300 -> 999)
    traces_file = out_dir / "evidence" / "lineage_traces.json"
    traces = json.loads(traces_file.read_text(encoding="utf-8"))
    for trace in traces:
        if trace["metric_node"]["node_id"].endswith("_sum_revenue"):
            trace["metric_node"]["value_preview"] = 999.0
    traces_file.write_text(json.dumps(traces, indent=2), encoding="utf-8")

    gate = VerificationGate(cwd=tmp_path)
    tampered = gate.verify_notebook(out_dir / "app.py", run_session=False)
    assert not tampered.all_passed
    oracle = next(c for c in tampered.checks if c.stage == VerificationStage.NUMERIC_ORACLE)
    assert not oracle.passed
    assert any("Parquet recomputation mismatch" in d for d in oracle.diagnostics)


def test_acceptance_checks_fail_on_wrong_expected_value_and_pass_on_exact(tmp_path: Path) -> None:
    """`nouc verify --checks` validates caller-supplied expected figures and fails on mismatches."""
    csv_path = tmp_path / "rev.csv"
    csv_path.write_text("region,revenue\nNorth,100.0\nSouth,200.0\n", encoding="utf-8")
    out_dir = tmp_path / "built"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Check revenue",
        input_paths=[csv_path],
        output_dir=out_dir,
        acceptance_checks=[
            AcceptanceCheck(metric_id="metric_rev_sum_revenue", expected=300.0, tolerance=0.01)
        ],
    )
    assert report.all_passed

    wrong_checks = tmp_path / "wrong_checks.json"
    wrong_checks.write_text(
        json.dumps([{"metric_id": "metric_rev_sum_revenue", "expected": 500.0, "tolerance": 0.01}]),
        encoding="utf-8",
    )
    runner = CliRunner()
    bad_res = runner.invoke(cli_app, ["verify", str(out_dir / "app.py"), "--checks", str(wrong_checks)])
    assert bad_res.exit_code == 1
    assert "Acceptance check failed" in bad_res.output or "FAIL" in bad_res.output

    good_checks = tmp_path / "good_checks.json"
    good_checks.write_text(
        json.dumps([{"metric_id": "metric_rev_sum_revenue", "expected": 300.0, "tolerance": 0.01}]),
        encoding="utf-8",
    )
    good_res = runner.invoke(cli_app, ["verify", str(out_dir / "app.py"), "--checks", str(good_checks)])
    assert good_res.exit_code == 0, good_res.output


def test_mak_flag_fails_closed_when_mak_is_missing_from_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--mak` fails closed with exit code 1 when `mak` is not installed on PATH."""
    nb = tmp_path / "app.py"
    nb.write_text("import marimo\napp = marimo.App()\n@app.cell\ndef c():\n    x = 1\n    return (x,)\n", encoding="utf-8")
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "mak" else real_which(name))

    gate = VerificationGate(cwd=tmp_path)
    mak_res = gate.run_mak_verifier(nb, require_installed=True)
    assert not mak_res.passed
    assert not mak_res.skipped
    assert any("found on PATH" in d for d in mak_res.diagnostics)

    cli_res = CliRunner().invoke(cli_app, ["verify", str(nb), "--mak"])
    assert cli_res.exit_code == 1


def test_verify_auto_detects_sibling_recording_for_scenario_checks_and_fails_when_absent(
    tmp_path: Path,
) -> None:
    """`nouc verify app.py` without `--recording` auto-detects sibling `recording/` and still fails closed when absent."""
    csv_path = tmp_path / "rev.csv"
    csv_path.write_text("region,revenue\nNorth,100.0\nSouth,200.0\n", encoding="utf-8")
    out_dir = tmp_path / "built"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Check revenue across baseline and scenario states",
        input_paths=[csv_path],
        output_dir=out_dir,
        export_recording=True,
        acceptance_checks=[
            AcceptanceCheck(metric_id="metric_rev_sum_revenue", expected=300.0, state="baseline"),
            AcceptanceCheck(metric_id="metric_rev_sum_revenue", expected=270.0, state="downside"),
            AcceptanceCheck(metric_id="metric_rev_sum_revenue", expected=330.0, state="upside"),
        ],
    )
    assert report.all_passed

    runner = CliRunner()
    # Without --recording, sibling recording/recording.json is auto-detected (fixes `pixi check-app`)
    auto_res = runner.invoke(cli_app, ["verify", str(out_dir / "app.py")])
    assert auto_res.exit_code == 0, auto_res.output
    assert "recording_verify" in auto_res.output

    # When sibling recording/ is removed, scenario checks still fail closed requiring --recording
    shutil.rmtree(out_dir / "recording")
    missing_res = runner.invoke(cli_app, ["verify", str(out_dir / "app.py")])
    assert missing_res.exit_code == 1
    assert "requires --recording" in missing_res.output or "FAIL" in missing_res.output
