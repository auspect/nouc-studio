"""Unit tests for VerificationGate (Marimo 0.26+), Monty Sandbox, Pointblank QA, disclosure, and introspection."""

import subprocess
from pathlib import Path

import polars as pl
import pytest

from nouc_studio.graph import (
    GraphNode,
    LineageGraphEngine,
    NodeKind,
    SourceCoordinates,
    UncertaintyProfile,
)
from nouc_studio.verification import (
    MontySandboxRunner,
    VerificationGate,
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
