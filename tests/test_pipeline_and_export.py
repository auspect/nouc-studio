"""End-to-end tests for the Marimo 0.26+ pipeline and marimo-export 0.3+ recordings."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import polars as pl
import pytest

from nouc_studio.config import NoucConfig
from nouc_studio.export import read_recording_state, verify_recording
from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.notebook.generator import NotebookGenerator
from nouc_studio.pipeline import AnalysisPipeline, EmptyIngestionError
from nouc_studio.verification.gate import VerificationGate


def _write_sample_inputs(root: Path) -> list[Path]:
    csv_path = root / "revenue.csv"
    csv_path.write_text(
        "region,quarter,revenue,cost,customers\n"
        "North,Q1,120000,72000,45\n"
        "North,Q2,135000,79000,52\n"
        "South,Q1,98000,64000,38\n"
        "South,Q2,110000,69500,41\n"
        "West,Q1,150000,88000,61\n"
        "West,Q2,162000,92000,67\n",
        encoding="utf-8",
    )
    md_path = root / "methodology.md"
    md_path.write_text(
        "# Revenue Policy\n\nAll revenue figures are reported in USD before tax.\n",
        encoding="utf-8",
    )
    py_path = root / "metrics.py"
    py_path.write_text(
        "def gross_margin(revenue: float, cost: float) -> float:\n"
        "    return (revenue - cost) / revenue\n",
        encoding="utf-8",
    )
    return [csv_path, md_path, py_path]


def test_empty_ingestion_raises_by_default(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    with pytest.raises(EmptyIngestionError, match="allow_demo_fallback"):
        pipeline.run(
            user_need="Audit revenue",
            input_paths=[empty_dir],
            output_dir=tmp_path / "out",
        )


def test_empty_ingestion_allows_explicit_demo_fallback(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    out_dir = tmp_path / "demo_out"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Demo analysis",
        input_paths=[empty_dir],
        output_dir=out_dir,
        allow_demo_fallback=True,
        export_recording=False,
    )
    assert report.all_passed
    assert any("synthetic demo fallback" in w for w in report.warnings)
    assert (out_dir / "app.py").is_file()


def test_end_to_end_pipeline_relocation_and_marimo_export(tmp_path: Path) -> None:
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    inputs = _write_sample_inputs(inputs_dir)
    out_dir = tmp_path / "build"

    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Analyze regional revenue, cost, and customer count",
        input_paths=inputs,
        output_dir=out_dir,
        app_title="Regional Revenue Audit",
        export_recording=True,
        render_offline_html=True,
    )

    assert report.all_passed, f"Pipeline verification failed: {report.verification_report}"
    assert len(report.manifest.ingested_files) == 3
    assert report.lineage_node_count > 0
    assert report.lineage_edge_count > 0
    assert report.recording_report is not None
    assert report.recording_report.verified is True
    assert set(report.recording_report.states) == {"baseline", "downside", "upside"}
    assert report.recording_report.offline_html_path is not None
    offline_html = Path(report.recording_report.offline_html_path)
    recording_dir = Path(report.recording_report.output_dir)
    assert offline_html.is_file()

    # Verify cryptographic recording integrity independently of Marimo
    ok, detail = verify_recording(recording_dir)
    assert ok, detail

    # Read back Python states and verify additive metrics scale while row counts stay invariant
    base_state = read_recording_state(recording_dir, "baseline")
    down_state = read_recording_state(recording_dir, "downside")
    up_state = read_recording_state(recording_dir, "upside")

    base_metrics = base_state["metrics_summary"]["metrics"]
    down_metrics = down_state["metrics_summary"]["metrics"]
    up_metrics = up_state["metrics_summary"]["metrics"]

    def _by_role(metrics: list[dict[str, object]], kind: str) -> dict[str, object]:
        if kind == "revenue":
            return next(m for m in metrics if m["scalable"] and "revenue" in str(m["label"]).lower())
        if kind == "customers":
            return next(m for m in metrics if "total customers" in str(m["label"]).lower())
        return next(m for m in metrics if m["unit"] == "rows")

    assert _by_role(base_metrics, "revenue")["value"] == pytest.approx(775000.0)
    assert _by_role(down_metrics, "revenue")["value"] == pytest.approx(697500.0)
    assert _by_role(up_metrics, "revenue")["value"] == pytest.approx(852500.0)
    assert _by_role(base_metrics, "customers")["value"] == pytest.approx(304.0)
    assert _by_role(down_metrics, "customers")["value"] == pytest.approx(304.0)
    assert _by_role(up_metrics, "customers")["value"] == pytest.approx(304.0)
    assert _by_role(base_metrics, "rows")["value"] == 6.0
    assert _by_role(down_metrics, "rows")["value"] == 6.0
    assert _by_role(up_metrics, "rows")["value"] == 6.0
    assert len(base_state["active_dataset"]) == 6
    # active_dataset in upside must scale revenue/cost, NEVER customers!
    up_cols = set(up_state["active_dataset"][0].keys())
    assert "revenue_scenario" in up_cols
    assert "cost_scenario" in up_cols
    assert "customers_scenario" not in up_cols

    # Offline HTML report must contain zero CDN links and embed all 3 scenario names
    html_text = offline_html.read_text(encoding="utf-8")
    assert "cdn.jsdelivr.net" not in html_text
    assert "unpkg.com" not in html_text
    assert "baseline" in html_text and "downside" in html_text and "upside" in html_text

    # No memory files or Studio dependencies leaked into output directory
    assert not (out_dir / "adaptive_memory_snapshot.json").exists()
    assert not (out_dir / ".insights").exists()
    app_source = (out_dir / "app.py").read_text(encoding="utf-8")
    assert "marimo_studio" not in app_source
    assert "wigglystuff" not in app_source
    assert "cdn.jsdelivr.net" not in app_source

    # Relocate the generated app directory and verify it still runs in isolation
    relocated = tmp_path / "relocated_app"
    shutil.copytree(out_dir, relocated)
    shutil.rmtree(inputs_dir)  # Prove no dependency on original input paths

    gate = VerificationGate(cwd=relocated)
    relocated_report = gate.verify_notebook(relocated / "app.py", run_session=True)
    assert relocated_report.all_passed, relocated_report


def test_generated_notebook_sql_helper_blocks_external_access(tmp_path: Path) -> None:
    """Import run_readonly_sql from a generated app.py and verify DuckDB hardening."""
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("item,amount\na,10\nb,20\n", encoding="utf-8")
    secret_path = tmp_path / "secret.txt"
    secret_path.write_text("TOP_SECRET_VALUE", encoding="utf-8")

    out_dir = tmp_path / "app_out"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Check sales",
        input_paths=[csv_path],
        output_dir=out_dir,
        export_recording=False,
    )
    assert report.all_passed

    probe = (
        "import importlib.util, json, polars as pl\n"
        f"spec = importlib.util.spec_from_file_location('gen_app', {str(out_dir / 'app.py')!r})\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "tables = {'active_dataset': pl.DataFrame({'item': ['a', 'b'], 'amount': [10, 20]})}\n"
        "ok_df, ok_err = mod.execute_readonly_sql('SELECT SUM(amount) AS total FROM active_dataset', tables)\n"
        f"bad_df, bad_err = mod.execute_readonly_sql(\"SELECT * FROM read_csv({str(secret_path)!r})\", tables)\n"
        "drop_df, drop_err = mod.execute_readonly_sql('DROP TABLE active_dataset', tables)\n"
        "ext_df, ext_err = mod.execute_readonly_sql('SELECT * FROM duckdb_extensions()', tables)\n"
        "rng_df, rng_err = mod.execute_readonly_sql('SELECT * FROM range(10000000000)', tables)\n"
        "print(json.dumps({\n"
        "  'ok_total': float(ok_df['total'][0]) if ok_df is not None else None,\n"
        "  'ok_err': ok_err,\n"
        "  'bad_err': bad_err,\n"
        "  'drop_err': drop_err,\n"
        "  'ext_err': ext_err,\n"
        "  'rng_rows': rng_df.height,\n"
        "  'rng_err': rng_err,\n"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip())
    assert payload["ok_total"] == 30
    assert payload["ok_err"] is None
    assert payload["bad_err"] is not None
    assert payload["drop_err"] is not None
    assert payload["ext_err"] is not None
    assert payload["rng_rows"] == 500
    assert payload["rng_err"] is None


def test_generator_escapes_hostile_title_and_keeps_valid_python(tmp_path: Path) -> None:
    """Hostile titles/descriptions must be HTML-escaped in rendered output and keep valid Python."""
    import importlib.util

    df = pl.DataFrame({"val": [1.0, 2.0]})
    engine = LineageGraphEngine()
    generator = NotebookGenerator(output_dir=tmp_path / "hostile")
    df.write_parquet(generator.data_dir / "main.parquet")
    bundle = generator.generate(
        app_title='Hostile """ <script>alert(1)</script>',
        user_need='Need with """ triple quotes and <img onerror=alert(1)>',
        graph=engine,
        traces=[],
        qa_reports=[],
    )
    gate = VerificationGate(cwd=tmp_path)
    res = gate.verify_notebook(Path(bundle.notebook_path), run_session=False)
    assert res.all_passed, res

    spec = importlib.util.spec_from_file_location("hostile_nb", bundle.notebook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _, defs = mod.app.run()
    rendered_html = defs["overview_panel"].text
    assert "<script>alert(1)</script>" not in rendered_html
    assert "<img onerror=alert(1)>" not in rendered_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered_html
    assert "&lt;img onerror=alert(1)&gt;" in rendered_html


def test_displayed_export_command_quotes_spaces_and_includes_replace(tmp_path: Path) -> None:
    """Displayed CLI commands quote paths with spaces and include `--replace` for re-exporting."""
    from typer.testing import CliRunner

    from nouc_studio.cli import app as cli_app

    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("region,revenue\nNorth,100.0\nSouth,200.0\n", encoding="utf-8")
    out_dir = tmp_path / "my analysis app"

    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Check sales",
        input_paths=[csv_path],
        output_dir=out_dir,
        export_recording=True,
    )
    assert report.all_passed
    bundle = report.notebook_bundle
    assert f'"{bundle.notebook_path}"' in bundle.launch_run_command
    assert f'"{bundle.notebook_path}"' in bundle.launch_edit_command
    assert f'"{bundle.notebook_path}"' in bundle.export_recording_command
    assert f'"{out_dir / "recording"}"' in bundle.export_recording_command
    assert "--replace" in bundle.export_recording_command

    # Without --replace, exporting into the existing recording directory still fails closed
    no_replace = CliRunner().invoke(
        cli_app,
        ["export", bundle.notebook_path, "--output", str(out_dir / "recording")],
    )
    assert no_replace.exit_code == 1
    assert "already exists" in no_replace.output

    # Re-running `nouc export ... --replace` against the already-exported recording directory succeeds
    re_export = CliRunner().invoke(
        cli_app,
        [
            "export",
            bundle.notebook_path,
            "--output",
            str(out_dir / "recording"),
            "--replace",
        ],
    )
    assert re_export.exit_code == 0, re_export.output
    ok, detail = verify_recording(out_dir / "recording")
    assert ok, detail
