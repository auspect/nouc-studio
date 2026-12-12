"""Business-facing exploratory summaries must respect additivity, never scale counts, and surface LLM failures."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from nouc_studio.config import NoucConfig
from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.ingestion.pipeline import MultimodalIngestor
from nouc_studio.pipeline.planner import (
    is_count_measure,
    is_scalable_column,
    plan_exploratory_metrics,
)
from nouc_studio.pipeline.runner import AnalysisPipeline
from nouc_studio.verification.monty_sandbox import MontySandboxRunner

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("source", "count_column", "expected_total", "descriptive_values", "rows"),
    [
        (
            "demo_3_ai_infra_finops/frontier_llm_routing_2026.xlsx",
            "monthly_requests_k",
            5560.0,
            {"p99_ttft_ms": 285.0, "cost_per_1m_tokens_usd": 1.4567},
            6,
        ),
        (
            "demo_2_clinical_biotech/phase2_patient_cohorts.xlsx",
            "enrolled_patients",
            155.0,
            {"tumor_shrinkage_median_pct": 41.74, "ctdna_molecular_response_pct": 58.075},
            5,
        ),
    ],
)
def test_real_demo_plans_keep_counts_non_scalable_and_never_total_non_additive_measures(
    tmp_path: Path,
    source: str,
    count_column: str,
    expected_total: float,
    descriptive_values: dict[str, float],
    rows: int,
) -> None:
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths(
        [EXAMPLES / source]
    )
    specs, warnings = plan_exploratory_metrics(
        user_need="Explain the source data honestly.",
        manifest=manifest,
        llm_model="offline",
    )
    assert warnings == []
    sandbox = MontySandboxRunner()
    totals = {spec.column_name: spec for spec in specs if spec.aggregation == "sum"}
    assert set(totals) == {count_column}
    total = totals[count_column]
    # Enrolled patients and request counts are discrete counts: summed across rows, NEVER scaled under % shocks.
    assert total.is_count is True
    assert total.scalable is False
    assert total.unit == "count"
    assert total.monty_expression == "round(sum(values), 4)"
    assert sandbox.run_snippet(total.monty_expression, inputs=total.monty_inputs).return_value == expected_total

    coverage = next(spec for spec in specs if spec.aggregation == "count")
    assert coverage.monty_inputs == {"row_count": rows}
    assert coverage.is_count is True
    assert coverage.scalable is False
    assert coverage.epistemic_uncertainty_pct is None

    means = {spec.column_name: spec for spec in specs if spec.aggregation == "mean"}
    for column, expected in descriptive_values.items():
        metric = means[column]
        assert metric.label.startswith("Descriptive Mean ")
        assert metric.scalable is False
        assert "Unweighted arithmetic mean of non-null source rows" in metric.assumptions[0]
        result = sandbox.run_snippet(metric.monty_expression, inputs=metric.monty_inputs)
        assert result.succeeded
        assert result.return_value == pytest.approx(expected)


def test_counts_customers_orders_headcount_are_never_scaled_in_planner_or_notebook(
    tmp_path: Path,
) -> None:
    """Count columns (`customers`, `orders`, `headcount`, unknown ints) never scale under % shocks."""
    csv_path = tmp_path / "counts.csv"
    csv_path.write_text(
        "region,customers,orders,headcount\n"
        "North,48,120,10\n"
        "South,36,90,8\n"
        "West,60,150,12\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "counts_app"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Audit customer, order, and headcount totals.",
        input_paths=[csv_path],
        output_dir=out_dir,
        export_recording=False,
    )
    assert report.all_passed

    for col in ("customers", "orders", "headcount", "widget_batches"):
        assert is_count_measure(col, "Int64") is True
        assert is_scalable_column(col, "Int64") is False

    # Every metric planned from a count-only CSV must have scalable=False
    assert all(not spec.scalable for spec in report.planned_metrics)

    # Load generated app.py and evaluate +10% shock directly
    spec = importlib.util.spec_from_file_location("counts_gen_app", out_dir / "app.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    traces = json.loads((out_dir / "evidence" / "lineage_traces.json").read_text(encoding="utf-8"))
    summary, rows = mod.evaluate_scenario(traces, 10.0, "All grades (A-F)")
    by_label = {m["label"]: m for m in summary["metrics"]}

    assert by_label["Total Customers — Counts"]["value"] == pytest.approx(144.0)
    assert by_label["Total Orders — Counts"]["value"] == pytest.approx(360.0)
    assert by_label["Total Headcount — Counts"]["value"] == pytest.approx(30.0)
    assert all(not m["scalable"] for m in summary["metrics"])
    assert all(r["Scaled by Scenario"] == "Fixed (count)" for r in rows)

    lineage = json.loads((out_dir / "evidence" / "lineage_graph.json").read_text(encoding="utf-8"))
    scalable_map = mod.extract_scalable_columns(lineage)
    assert scalable_map.get("counts") == []


def test_monetary_revenue_scales_while_counts_and_latency_stay_fixed(tmp_path: Path) -> None:
    """Revenue and cost scale; latency_ms, confidence_weight, and customers never scale."""
    csv_path = tmp_path / "mixed.csv"
    csv_path.write_text(
        "segment,revenue,operating_cost,latency_ms,customers\n"
        "A,100000,40000,45.0,12\n"
        "B,200000,80000,55.0,18\n",
        encoding="utf-8",
    )
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths([csv_path])
    specs, _ = plan_exploratory_metrics(user_need="Compare revenue and latency.", manifest=manifest)
    by_id = {s.metric_id: s for s in specs}

    assert by_id["metric_mixed_sum_revenue"].scalable is True
    assert by_id["metric_mixed_sum_revenue"].unit == ""  # Never fake unit 'total'
    assert by_id["metric_mixed_sum_operating_cost"].scalable is True
    assert by_id["metric_mixed_mean_latency_ms"].scalable is False
    assert by_id["metric_mixed_row_count"].scalable is False
    # Hero order: primary numeric metric comes before Total Records
    assert specs[0].metric_id == "metric_mixed_sum_revenue"


def test_rate_duration_and_unit_price_have_descriptive_means_only(tmp_path: Path) -> None:
    source = tmp_path / "operations.csv"
    source.write_text(
        "error_rate,duration_seconds,unit_price_usd\n0.01,10,2.5\n0.03,30,7.5\n",
        encoding="utf-8",
    )
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths([source])

    specs, _ = plan_exploratory_metrics(user_need="Review service operations.", manifest=manifest)

    assert not any(spec.aggregation == "sum" for spec in specs)
    assert {spec.column_name for spec in specs if spec.aggregation == "mean"} == {
        "error_rate", "duration_seconds", "unit_price_usd",
    }
    assert all(not spec.scalable for spec in specs)


def test_ast_metadata_stays_ingested_without_executive_metrics(tmp_path: Path) -> None:
    source = tmp_path / "codebase_revenue.csv"
    source.write_text("revenue_usd,operating_cost\n100,40\n200,70\n", encoding="utf-8")
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths(
        [source, EXAMPLES / "sample_bundle/pricing_model.py", EXAMPLES / "sample_bundle/methodology_notes.md"]
    )
    assert manifest.code_symbols
    assert manifest.code_symbols_parquet is not None
    assert Path(manifest.code_symbols_parquet).exists()
    assert any(table.table_id == "codebase_ast_symbols" for table in manifest.tabular_artifacts)

    specs, _ = plan_exploratory_metrics(user_need="Explain revenue and source coverage.", manifest=manifest)

    assert not any(spec.table_id == "codebase_ast_symbols" for spec in specs)
    assert any(spec.metric_id == "metric_codebase_revenue_row_count" for spec in specs)
    assert any(spec.metric_id == "metric_document_evidence_chunks" for spec in specs)
    assert {spec.column_name for spec in specs if spec.aggregation == "sum"} == {
        "revenue_usd", "operating_cost",
    }


def test_optional_llm_missing_extra_surfaces_explicit_warning(tmp_path: Path) -> None:
    source = tmp_path / "sales.csv"
    source.write_text("sales\n100\n200\n", encoding="utf-8")
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths([source])

    specs, warnings = plan_exploratory_metrics(
        user_need="Review sales.",
        manifest=manifest,
        llm_model="ollama:test-model",
    )
    assert specs
    assert len(warnings) == 1
    assert "llm" in warnings[0].lower() or "failed" in warnings[0].lower()


def test_float_counts_stay_non_scalable_and_fractional_count_means_preserve_decimals(
    tmp_path: Path,
) -> None:
    """Float-typed counts (`visitors_total`, unrecognized whole-number floats) do not scale, while fractional count means keep decimals."""
    from nouc_studio.pipeline.planner import scalable_columns_for_table

    csv_path = tmp_path / "float_counts.csv"
    csv_path.write_text(
        "segment,revenue,visitors_total,boxes_dispatched,orders\n"
        "A,100000.0,100.0,10.0,100\n"
        "B,200000.0,200.0,20.0,118\n"
        "C,300000.0,300.0,30.0,150\n",
        encoding="utf-8",
    )
    manifest = MultimodalIngestor(tmp_path / "data", LineageGraphEngine()).ingest_paths([csv_path])
    tbl = manifest.tabular_artifacts[0]
    assert scalable_columns_for_table(tbl) == ["revenue"]
    assert is_count_measure("visitors_total", "Float64") is True
    assert is_scalable_column("visitors_total", "Float64") is False
    assert is_count_measure("boxes_dispatched", "Float64", integer_valued=True) is True
    assert is_scalable_column("boxes_dispatched", "Float64", integer_valued=True) is False
    assert is_scalable_column("revenue", "Float64", integer_valued=True) is True

    # Verify generated app keeps visitors_total unscaled AND formats fractional count mean as 122.67 count
    orders_csv = tmp_path / "orders_mean.csv"
    orders_csv.write_text(
        "segment,orders,visitors_total,revenue\n"
        "A,100,100.0,100000.0\n"
        "B,118,200.0,200000.0\n"
        "C,150,300.0,300000.0\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "orders_app"
    pipeline = AnalysisPipeline(config=NoucConfig(project_root=tmp_path, default_llm_model="offline"))
    report = pipeline.run(
        user_need="Audit orders, visitors, and revenue.",
        input_paths=[orders_csv],
        output_dir=out_dir,
        export_recording=False,
    )
    assert report.all_passed

    spec = importlib.util.spec_from_file_location("orders_gen_app", out_dir / "app.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    traces = json.loads((out_dir / "evidence" / "lineage_traces.json").read_text(encoding="utf-8"))
    summary, _ = mod.evaluate_scenario(traces, 10.0, "All grades (A-F)")
    by_id = {m["metric_id"]: m for m in summary["metrics"]}
    assert by_id["metric_orders_mean_sum_orders"]["display_value"] == "368 count"
    assert by_id["metric_orders_mean_mean_orders"]["display_value"] == "122.67 count"
    assert by_id["metric_orders_mean_sum_visitors_total"]["scalable"] is False
    assert by_id["metric_orders_mean_sum_visitors_total"]["value"] == pytest.approx(600.0)
    assert by_id["metric_orders_mean_sum_revenue"]["scalable"] is True
    assert by_id["metric_orders_mean_sum_revenue"]["value"] == pytest.approx(660000.0)

    lineage = json.loads((out_dir / "evidence" / "lineage_graph.json").read_text(encoding="utf-8"))
    assert mod.extract_scalable_columns(lineage) == {"orders_mean": ["revenue"]}
