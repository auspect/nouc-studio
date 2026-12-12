"""Business-facing exploratory summaries must respect additivity and surface LLM failures."""

from pathlib import Path

import pytest

from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.ingestion.pipeline import MultimodalIngestor
from nouc_studio.pipeline.planner import plan_exploratory_metrics
from nouc_studio.verification.monty_sandbox import MontySandboxRunner

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("source", "additive_column", "expected_total", "descriptive_values", "rows"),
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
    additive_column: str,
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
    assert set(totals) == {additive_column}
    total = totals[additive_column]
    assert total.scalable is True
    assert sandbox.run_snippet(total.monty_expression, inputs=total.monty_inputs).return_value == expected_total

    coverage = next(spec for spec in specs if spec.aggregation == "count")
    assert coverage.monty_inputs == {"row_count": rows}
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
