"""Build, verify, and record the synthetic CSV vertical slice on Marimo 0.26+ and marimo-export 0.3+.

Run from a checkout: uv run python examples/offline_walkthrough.py
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from nouc_studio.config import NoucConfig
from nouc_studio.export.recorder import read_recording_state
from nouc_studio.pipeline.runner import AnalysisPipeline
from nouc_studio.verification.gate import AcceptanceCheck

ROOT = Path(__file__).resolve().parents[1]


def build_walkthrough_acceptance_checks(*, include_scenarios: bool) -> list[AcceptanceCheck]:
    """Independently calculated expectations for the 6-row synthetic CSV."""
    checks = [
        AcceptanceCheck(
            metric_id="metric_quarterly_financials_row_count",
            expected=6.0,
            tolerance=0.0,
            state="baseline",
            description="Six input rows in quarterly_financials.csv",
        ),
        AcceptanceCheck(
            metric_id="metric_quarterly_financials_sum_revenue",
            expected=691900.0,
            tolerance=1e-2,
            state="baseline",
            description="Hand-computed sum of synthetic revenue column",
        ),
        AcceptanceCheck(
            metric_id="metric_quarterly_financials_sum_operating_cost",
            expected=252100.0,
            tolerance=1e-2,
            state="baseline",
            description="Hand-computed sum of synthetic operating_cost column",
        ),
    ]
    if include_scenarios:
        checks.extend(
            [
                AcceptanceCheck(
                    metric_id="metric_quarterly_financials_sum_revenue",
                    expected=622710.0,
                    tolerance=1e-2,
                    state="downside",
                    description="-10% shock on additive revenue",
                ),
                AcceptanceCheck(
                    metric_id="metric_quarterly_financials_row_count",
                    expected=6.0,
                    tolerance=0.0,
                    state="downside",
                    description="Row count must remain invariant under -10% shock",
                ),
                AcceptanceCheck(
                    metric_id="metric_quarterly_financials_sum_revenue",
                    expected=761090.0,
                    tolerance=1e-2,
                    state="upside",
                    description="+10% shock on additive revenue",
                ),
                AcceptanceCheck(
                    metric_id="metric_quarterly_financials_row_count",
                    expected=6.0,
                    tolerance=0.0,
                    state="upside",
                    description="Row count must remain invariant under +10% shock",
                ),
            ]
        )
    return checks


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
    acceptance_checks = build_walkthrough_acceptance_checks(include_scenarios=not args.skip_export)
    pipeline = AnalysisPipeline(config)
    report = pipeline.run(
        user_need="Inspect six synthetic records, their exploratory totals, lineage, and scenario sensitivity.",
        input_paths=[ROOT / "examples" / "sample_bundle" / "quarterly_financials.csv"],
        output_dir=output,
        app_title="Synthetic data walkthrough",
        acceptance_checks=acceptance_checks,
        run_ty=True,
        export_recording=not args.skip_export,
        render_offline_html=not args.skip_export,
    )
    if not report.all_passed:
        raise RuntimeError("Build or verification checks failed. Inspect pipeline_report.json.")

    recording_scenarios: dict[str, dict[str, float]] = {}
    recording_stats: dict[str, object] | None = None
    if report.recording_report is not None:
        recording_dir = Path(report.recording_report.output_dir)
        for alias in ("baseline", "downside", "upside"):
            state = read_recording_state(recording_dir, alias)
            metrics = {m["metric_id"]: m for m in state["metrics_summary"]["metrics"]}
            rev = next(v for k, v in metrics.items() if k.endswith("_sum_revenue"))
            rows = next(v for k, v in metrics.items() if k.endswith("_row_count"))
            # Also confirm latency_ms was NOT scaled into active_dataset in upside/downside
            dataset_cols = list(state["active_dataset"][0].keys()) if state.get("active_dataset") else []
            if "latency_ms_scenario" in dataset_cols:
                raise RuntimeError(f"State '{alias}': non-additive latency_ms was scaled in active_dataset.")
            recording_scenarios[alias] = {"revenue": float(rev["value"]), "row_count": float(rows["value"])}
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
