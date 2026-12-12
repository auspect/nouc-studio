"""Deterministic 5-stage analysis & evidence pipeline on Marimo 0.26+ and marimo-export 0.3+."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import polars as pl
from pydantic import BaseModel, Field

from nouc_studio.config import NoucConfig
from nouc_studio.export.recorder import RecordingExportReport, record_notebook_states
from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.graph.models import (
    EdgeKind,
    GraphNode,
    MetricLineageTrace,
    NodeKind,
    UncertaintyProfile,
)
from nouc_studio.ingestion.pipeline import IngestionManifest, MultimodalIngestor
from nouc_studio.notebook.generator import GeneratedNotebookBundle, NotebookGenerator
from nouc_studio.pipeline.planner import (
    MetricSpec,
    plan_exploratory_metrics,
    scalable_columns_for_table,
)
from nouc_studio.verification.disclosure import DisclosureAuditReport, audit_explanation_disclosure
from nouc_studio.verification.gate import (
    AcceptanceCheck,
    VerificationGate,
    VerificationSuiteReport,
    load_acceptance_checks,
)
from nouc_studio.verification.monty_sandbox import MontySandboxRunner
from nouc_studio.verification.pointblank_qa import (
    PointblankValidationReport,
    run_pointblank_validation,
)


class EmptyIngestionError(ValueError):
    """Raised when no usable inputs were ingested and demo fallback is disabled."""


class PipelineStageTelemetry(BaseModel):
    """Execution timing and summary for one deterministic pipeline stage."""

    stage_id: str
    label: str
    duration_ms: float
    status: str
    summary: str


class PipelineReport(BaseModel):
    """Complete deliverable and verification report for a Nouc Studio build."""

    app_title: str
    user_need: str
    stage_order: list[str]
    stage_telemetry: list[PipelineStageTelemetry] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    manifest: IngestionManifest
    planned_metrics: list[MetricSpec] = Field(default_factory=list)
    pointblank_reports: list[PointblankValidationReport] = Field(default_factory=list)
    traces: list[MetricLineageTrace] = Field(default_factory=list)
    notebook_bundle: GeneratedNotebookBundle
    verification_report: VerificationSuiteReport
    disclosure_audits: list[DisclosureAuditReport] = Field(default_factory=list)
    recording_report: RecordingExportReport | None = None
    lineage_node_count: int
    lineage_edge_count: int

    @property
    def all_passed(self) -> bool:
        return (
            self.verification_report.all_passed
            and all(qa.all_passed for qa in self.pointblank_reports)
            and all(audit.passed for audit in self.disclosure_audits)
            and (self.recording_report is None or self.recording_report.verified)
        )


class AnalysisPipeline:
    """Sequential, deterministic, offline-first analysis compiler.

    Stages:
        1. ``1_ingest`` — Multimodal ingestion with SHA-256 provenance (fails explicitly on empty inputs unless ``allow_demo_fallback=True``).
        2. ``2_plan`` — Conservative metric planning with unified additivity/count rules (optional LLM assumption if ``[llm]`` extra is installed).
        3. ``3_compute_and_qa`` — Pointblank QA, real Monty sandbox evaluation, and rustworkx lineage DAG.
        4. ``4_generate_notebook`` — Idiomatic PEP 723 Marimo 0.26+ notebook + evidence JSON + recording plan (+ optional ``marimo-export`` recording).
        5. ``5_verify`` — Deterministic gate (`marimo check --strict`, isolated `marimo export session`, `ruff`, independent Parquet/acceptance numeric oracle, optional `ty`/`mak`/`recording`) + disclosure audit.
    """

    def __init__(self, config: NoucConfig | None = None) -> None:
        self.config = config or NoucConfig()
        self.monty = MontySandboxRunner(max_duration_secs=self.config.monty_timeout_ms / 1000.0)

    def run(
        self,
        *,
        user_need: str,
        input_paths: list[Path],
        output_dir: Path,
        app_title: str = "Nouc Analysis Notebook",
        metric_specs: list[MetricSpec] | None = None,
        acceptance_checks: list[AcceptanceCheck] | Path | None = None,
        allow_demo_fallback: bool = False,
        run_ty: bool = False,
        run_mak: bool = False,
        export_recording: bool = False,
        render_offline_html: bool = False,
        on_stage: Callable[[str, str], None] | None = None,
    ) -> PipelineReport:
        """Execute all deterministic stages and write `pipeline_report.json`."""
        output_dir = output_dir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        data_dir = output_dir / "data"
        graph = LineageGraphEngine()
        telemetry: list[PipelineStageTelemetry] = []
        warnings: list[str] = []

        resolved_checks: list[AcceptanceCheck] = (
            load_acceptance_checks(acceptance_checks)
            if isinstance(acceptance_checks, Path)
            else list(acceptance_checks or [])
        )

        def notify(stage_id: str, label: str) -> None:
            if on_stage is not None:
                on_stage(stage_id, label)

        # Stage 1: Ingest
        notify("1_ingest", "Multimodal Ingestion & SHA-256 Provenance")
        t0 = time.perf_counter()
        ingestor = MultimodalIngestor(output_data_dir=data_dir, graph=graph)
        manifest = ingestor.ingest_paths(input_paths)
        if not manifest.tabular_artifacts and not manifest.document_artifacts and not manifest.code_symbols:
            if not allow_demo_fallback:
                raise EmptyIngestionError(
                    f"No supported input files were ingested from {[str(p) for p in input_paths]}. "
                    "Provide valid local files or pass allow_demo_fallback=True for synthetic demo data."
                )
            fallback_csv = data_dir / "synthetic_demo_metrics.csv"
            data_dir.mkdir(parents=True, exist_ok=True)
            fallback_csv.write_text(
                "segment,revenue_usd,cost_usd\nEnterprise,125000.0,45000.0\nMidMarket,84000.0,31000.0\nSMB,49500.0,22000.0\n",
                encoding="utf-8",
            )
            manifest = ingestor.ingest_paths([fallback_csv])
            warnings.append("Used explicit synthetic demo fallback dataset because no input files were found.")

        # Attach unified scenario scalability metadata onto each ingested table source node
        for tbl in manifest.tabular_artifacts:
            src_node_id = f"src_tbl_{tbl.table_id}"
            if graph.has_node(src_node_id):
                src_node = graph.get_node(src_node_id)
                src_node.metadata["table_id"] = tbl.table_id
                src_node.metadata["scalable_columns"] = scalable_columns_for_table(tbl)

        telemetry.append(
            PipelineStageTelemetry(
                stage_id="1_ingest",
                label="Multimodal Ingestion & SHA-256 Provenance",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                status="completed",
                summary=(
                    f"{len(manifest.ingested_files)} files -> {len(manifest.tabular_artifacts)} tables, "
                    f"{len(manifest.document_artifacts)} docs, {len(manifest.code_symbols)} AST symbols."
                ),
            )
        )

        # Stage 2: Plan
        notify("2_plan", "Metric Planning")
        t0 = time.perf_counter()
        if metric_specs is not None:
            planned_metrics = list(metric_specs)
        else:
            planned_metrics, plan_warnings = plan_exploratory_metrics(
                user_need=user_need,
                manifest=manifest,
                llm_model=self.config.default_llm_model,
            )
            warnings.extend(plan_warnings)
        telemetry.append(
            PipelineStageTelemetry(
                stage_id="2_plan",
                label="Metric Planning",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                status="completed",
                summary=f"Planned {len(planned_metrics)} metric specifications.",
            )
        )

        # Stage 3: Compute & QA
        notify("3_compute_and_qa", "Pointblank QA, Monty Sandbox & Lineage DAG")
        t0 = time.perf_counter()
        pb_reports: list[PointblankValidationReport] = []
        for tbl in manifest.tabular_artifacts:
            df = pl.read_parquet(tbl.parquet_path)
            pb_reports.append(
                run_pointblank_validation(
                    df,
                    table_id=tbl.table_id,
                    graph=graph,
                    upstream_node_id=f"src_tbl_{tbl.table_id}",
                )
            )

        traces: list[MetricLineageTrace] = []
        for spec in planned_metrics:
            monty_res = self.monty.run_snippet(spec.monty_expression, inputs=spec.monty_inputs)
            if not monty_res.succeeded:
                raise RuntimeError(
                    f"Monty sandbox failed for metric '{spec.metric_id}' ({spec.monty_expression!r}): "
                    f"{monty_res.error_type}: {monty_res.error_message}"
                )
            computed_val = monty_res.return_value

            transform_id = f"tx_{spec.metric_id}"
            graph.add_node(
                GraphNode(
                    node_id=transform_id,
                    kind=NodeKind.TRANSFORM,
                    label=f"Transform: {spec.label}",
                    description=f"Polars + Monty calculation ({spec.aggregation} on `{spec.column_name}`).",
                    code_snippet=spec.polars_code,
                    formula_latex=spec.formula_latex,
                    value_preview=computed_val,
                    unit=spec.unit,
                    uncertainty=UncertaintyProfile(
                        extraction_confidence=1.0,
                        data_completeness=1.0,
                        validation_pass_rate=None,
                        epistemic_uncertainty_pct=spec.epistemic_uncertainty_pct,
                        assumptions=spec.assumptions,
                    ),
                )
            )
            src_tbl_node_id = f"src_tbl_{spec.table_id}"
            val_pb_node_id = f"val_pb_{spec.table_id}"
            if graph.has_node(src_tbl_node_id):
                graph.add_edge(
                    src_tbl_node_id,
                    transform_id,
                    EdgeKind.TRANSFORMED_BY,
                    rationale=f"Expression `{spec.polars_code}` reads `{spec.table_id}`.",
                )
            if graph.has_node(val_pb_node_id):
                graph.add_edge(
                    val_pb_node_id,
                    transform_id,
                    EdgeKind.VALIDATED_BY,
                    rationale=f"Pointblank QA validates `{spec.table_id}`.",
                )
            for a_idx, assumption_text in enumerate(spec.assumptions, start=1):
                assump_id = f"assump_{spec.metric_id}_{a_idx}"
                graph.add_node(
                    GraphNode(
                        node_id=assump_id,
                        kind=NodeKind.ASSUMPTION,
                        label=f"Assumption #{a_idx} ({spec.label})",
                        description=assumption_text,
                        uncertainty=UncertaintyProfile(
                            epistemic_uncertainty_pct=(
                                round(spec.epistemic_uncertainty_pct * 0.5, 2)
                                if spec.epistemic_uncertainty_pct is not None
                                else None
                            ),
                            assumptions=[assumption_text],
                        ),
                    )
                )
                graph.add_edge(assump_id, transform_id, EdgeKind.CONSTRAINED_BY, rationale=assumption_text)

            graph.add_node(
                GraphNode(
                    node_id=spec.metric_id,
                    kind=NodeKind.METRIC,
                    label=spec.label,
                    description=f"Computed metric `{spec.label}` for: {user_need[:120]}",
                    code_snippet=spec.polars_code,
                    formula_latex=spec.formula_latex,
                    value_preview=computed_val,
                    unit=spec.unit,
                    metadata={
                        "table_id": spec.table_id,
                        "column_name": spec.column_name,
                        "aggregation": spec.aggregation,
                        "is_count": spec.is_count,
                        "scalable": spec.scalable,
                        "exploratory": spec.exploratory,
                    },
                    uncertainty=UncertaintyProfile(
                        extraction_confidence=1.0,
                        data_completeness=1.0,
                        validation_pass_rate=None,
                        epistemic_uncertainty_pct=spec.epistemic_uncertainty_pct,
                        assumptions=spec.assumptions,
                    ),
                )
            )
            graph.add_edge(
                transform_id,
                spec.metric_id,
                EdgeKind.COMPUTES,
                rationale=f"Computes `{spec.label}` = {computed_val}.",
            )
            traces.append(graph.trace_metric_lineage(spec.metric_id))

        telemetry.append(
            PipelineStageTelemetry(
                stage_id="3_compute_and_qa",
                label="Pointblank QA, Monty Sandbox & Lineage DAG",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                status="completed",
                summary=f"Executed {len(traces)} Monty calculations and {len(pb_reports)} Pointblank QA suites.",
            )
        )

        # Stage 4: Generate Marimo 0.26+ Notebook & Recording Plan
        notify("4_generate_notebook", "Generate Marimo 0.26+ Notebook & Evidence")
        t0 = time.perf_counter()
        generator = NotebookGenerator(output_dir=output_dir)
        bundle = generator.generate(
            app_title=app_title,
            user_need=user_need,
            graph=graph,
            traces=traces,
            qa_reports=pb_reports,
        )
        if resolved_checks:
            checks_file = output_dir / "evidence" / "acceptance_checks.json"
            checks_file.write_text(
                json.dumps([c.model_dump(mode="json") for c in resolved_checks], indent=2),
                encoding="utf-8",
            )
        telemetry.append(
            PipelineStageTelemetry(
                stage_id="4_generate_notebook",
                label="Generate Marimo 0.26+ Notebook & Evidence",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                status="completed",
                summary=f"Generated {Path(bundle.notebook_path).name} + evidence JSON + recording.plan.yaml.",
            )
        )

        # Optional marimo-export recording
        recording_report: RecordingExportReport | None = None
        recording_dir: Path | None = None
        if export_recording:
            notify("4b_export_recording", "Record Verified States via marimo-export 0.3+")
            t0_exp = time.perf_counter()
            recording_dir = output_dir / "recording"
            recording_report = record_notebook_states(
                Path(bundle.notebook_path),
                recording_dir,
                plan_path=Path(bundle.recording_plan_path),
                replace=True,
                render_offline_html=render_offline_html,
            )
            telemetry.append(
                PipelineStageTelemetry(
                    stage_id="4b_export_recording",
                    label="Record Verified States via marimo-export 0.3+",
                    duration_ms=round((time.perf_counter() - t0_exp) * 1000.0, 2),
                    status="completed" if recording_report.verified else "failed",
                    summary=(
                        f"Recorded {len(recording_report.states)} states "
                        f"({recording_report.file_count} files, {recording_report.total_bytes} B)."
                    ),
                )
            )

        # Stage 5: Verify
        notify("5_verify", "Deterministic Verification Gate, Numeric Oracle & Disclosure Audit")
        t0 = time.perf_counter()
        gate = VerificationGate(
            cwd=self.config.project_root,
            monty_timeout_secs=self.config.monty_timeout_ms / 1000.0,
        )
        verification_report = gate.verify_notebook(
            Path(bundle.notebook_path),
            acceptance_checks=resolved_checks or None,
            run_ty=run_ty,
            run_session=True,
            run_mak=run_mak,
            recording_dir=recording_dir,
            auto_detect_recording=False,
        )
        disclosure_audits = [audit_explanation_disclosure(trace) for trace in traces]
        telemetry.append(
            PipelineStageTelemetry(
                stage_id="5_verify",
                label="Deterministic Verification Gate, Numeric Oracle & Disclosure Audit",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                status="completed" if verification_report.all_passed else "failed",
                summary=(
                    f"Gate passed={verification_report.all_passed}; "
                    f"disclosure audits={sum(a.passed for a in disclosure_audits)}/{len(disclosure_audits)}."
                ),
            )
        )

        report = PipelineReport(
            app_title=app_title,
            user_need=user_need,
            stage_order=[s.stage_id for s in telemetry],
            stage_telemetry=telemetry,
            warnings=warnings,
            manifest=manifest,
            planned_metrics=planned_metrics,
            pointblank_reports=pb_reports,
            traces=traces,
            notebook_bundle=bundle,
            verification_report=verification_report,
            disclosure_audits=disclosure_audits,
            recording_report=recording_report,
            lineage_node_count=graph.node_count,
            lineage_edge_count=graph.edge_count,
        )
        (output_dir / "pipeline_report.json").write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )
        return report
