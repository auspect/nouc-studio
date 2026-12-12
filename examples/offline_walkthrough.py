"""Build, verify, and record the synthetic CSV vertical slice on Marimo 0.26+ and marimo-export 0.3+.

Run from a checkout: uv run python examples/offline_walkthrough.py
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

from nouc_studio.config import NoucConfig
from nouc_studio.export.recorder import read_recording_state
from nouc_studio.pipeline.runner import AnalysisPipeline, PipelineReport

ROOT = Path(__file__).resolve().parents[1]


def check_figures(report: PipelineReport) -> None:
    """Compare computed figures against hand-calculated expectations for the synthetic CSV."""
    expectations = {("*", "count"): 6, ("revenue", "sum"): 691900.0, ("operating_cost", "sum"): 252100.0}
    values = {trace.metric_node.node_id: trace.metric_node.value_preview for trace in report.traces}
    for (column, aggregation), expected in expectations.items():
        matches = [
            spec for spec in report.planned_metrics
            if spec.column_name == column and spec.aggregation == aggregation
        ]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one {aggregation} metric for {column}.")
        actual = values[matches[0].metric_id]
        if not isinstance(actual, (int, float)) or not math.isclose(actual, expected, abs_tol=1e-6):
            raise RuntimeError(f"Incorrect {aggregation} for {column}: {actual!r}; expected {expected}.")


def check_recording_scenarios(recording_dir: Path) -> dict[str, dict[str, float]]:
    """Verify multi-state marimo-export scenarios: additive revenue scales, row counts stay fixed."""
    observed: dict[str, dict[str, float]] = {}
    for alias, factor in (("baseline", 1.0), ("downside", 0.9), ("upside", 1.1)):
        state = read_recording_state(recording_dir, alias)
        metrics = {m["metric_id"]: m for m in state["metrics_summary"]["metrics"]}
        rev = next(v for k, v in metrics.items() if k.endswith("_sum_revenue"))
        rows = next(v for k, v in metrics.items() if k.endswith("_row_count"))
        expected_rev = round(691900.0 * factor, 4)
        if not math.isclose(float(rev["value"]), expected_rev, abs_tol=1e-2):
            raise RuntimeError(f"State '{alias}': expected revenue {expected_rev}, got {rev['value']}.")
        if int(rows["value"]) != 6:
            raise RuntimeError(f"State '{alias}': row count must remain 6, got {rows['value']}.")
        observed[alias] = {"revenue": float(rev["value"]), "row_count": float(rows["value"])}
    return observed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "public-example")
    parser.add_argument("--skip-export", action="store_true", help="Skip marimo-export recording.")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("Output already exists. Choose a new directory with --output.")
    output.mkdir(parents=True)

    t0 = time.perf_counter()
    config = NoucConfig(
        _env_file=None,
        project_root=ROOT,
        default_llm_model="offline",
    )
    pipeline = AnalysisPipeline(config)
    report = pipeline.run(
        user_need="Inspect six synthetic records, their exploratory totals, lineage, and scenario sensitivity.",
        input_paths=[ROOT / "examples" / "sample_bundle" / "quarterly_financials.csv"],
        output_dir=output,
        app_title="Synthetic data walkthrough",
        run_ty=True,
        export_recording=not args.skip_export,
        render_offline_html=not args.skip_export,
    )
    check_figures(report)
    if not report.all_passed:
        raise RuntimeError("Build or verification checks failed. Inspect pipeline_report.json.")

    recording_scenarios: dict[str, dict[str, float]] = {}
    recording_stats: dict[str, object] | None = None
    if report.recording_report is not None:
        recording_scenarios = check_recording_scenarios(Path(report.recording_report.output_dir))
        recording_stats = {
            "states": report.recording_report.states,
            "file_count": report.recording_report.file_count,
            "total_bytes": report.recording_report.total_bytes,
            "duration_seconds": report.recording_report.duration_seconds,
            "verified": report.recording_report.verified,
            "offline_html_generated": report.recording_report.offline_html_path is not None,
        }

    elapsed = round(time.perf_counter() - t0, 2)
    print(
        json.dumps(
            {
                "input": "six synthetic CSV rows",
                "elapsed_seconds": elapsed,
                "expected_figures_passed": True,
                "verification_with_ty_passed": report.verification_report.all_passed,
                "recording": recording_stats,
                "scenario_values": recording_scenarios,
                "studio_required": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
