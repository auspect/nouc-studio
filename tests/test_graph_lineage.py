"""Unit tests for the Rustworkx calculation lineage DAG and honest uncertainty propagation."""

from pathlib import Path

from nouc_studio.graph import (
    EdgeKind,
    GraphNode,
    LineageGraphEngine,
    NodeKind,
    SourceCoordinates,
    TrustGrade,
    UncertaintyProfile,
)


def test_lineage_graph_trace_and_uncertainty_propagation(tmp_path: Path) -> None:
    engine = LineageGraphEngine()

    src_node = GraphNode(
        node_id="src_excel_q4",
        kind=NodeKind.SOURCE_FRAGMENT,
        label="Q4 Financial Workbook [Revenue]",
        description="Raw Q4 revenue sheet",
        coordinates=SourceCoordinates(
            file_path="finance/q4_results.xlsx",
            file_hash_sha256="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
            sheet_name="Revenue",
            cell_range="A1:E120",
        ),
        uncertainty=UncertaintyProfile(
            extraction_confidence=0.98,
            data_completeness=0.95,
            validation_pass_rate=None,
            epistemic_uncertainty_pct=1.5,
            caveats=["December regional adjustments pending final audit."],
        ),
    )
    val_node = GraphNode(
        node_id="val_pb_q4",
        kind=NodeKind.VALIDATION_CHECK,
        label="Pointblank QA: q4_revenue",
        description="Checked non-null and positive revenue constraints.",
        code_snippet="pb.Validate(data=q4).col_vals_gt(columns=['net_revenue'], value=0).interrogate()",
        uncertainty=UncertaintyProfile(
            validation_pass_rate=0.99,
            epistemic_uncertainty_pct=0.5,
        ),
    )
    assump_node = GraphNode(
        node_id="assump_fx",
        kind=NodeKind.ASSUMPTION,
        label="Constant FX Rate Assumption",
        description="EUR/USD conversion fixed at 1.08 for Q4 aggregation.",
        uncertainty=UncertaintyProfile(
            epistemic_uncertainty_pct=2.0,
            assumptions=["EUR/USD conversion fixed at 1.08 for Q4 aggregation."],
        ),
    )
    tx_node = GraphNode(
        node_id="tx_net_rev",
        kind=NodeKind.TRANSFORM,
        label="Aggregate Net Revenue",
        description="Sum net revenue across validated rows.",
        code_snippet="q4.filter(pl.col('valid')).select(pl.col('net_revenue').sum())",
        formula_latex=r"R_{\text{net}} = \sum_{i=1}^{N} r_i",
        uncertainty=UncertaintyProfile(epistemic_uncertainty_pct=1.0),
    )
    metric_node = GraphNode(
        node_id="metric_total_rev",
        kind=NodeKind.METRIC,
        label="Total Q4 Net Revenue",
        description="Headline audited Q4 revenue.",
        value_preview=1450000.0,
        unit="EUR",
        uncertainty=UncertaintyProfile(epistemic_uncertainty_pct=1.0),
    )

    for n in (src_node, val_node, assump_node, tx_node, metric_node):
        engine.add_node(n)

    engine.add_edge("src_excel_q4", "val_pb_q4", EdgeKind.VALIDATED_BY)
    engine.add_edge("src_excel_q4", "tx_net_rev", EdgeKind.TRANSFORMED_BY)
    engine.add_edge("val_pb_q4", "tx_net_rev", EdgeKind.VALIDATED_BY)
    engine.add_edge("assump_fx", "tx_net_rev", EdgeKind.CONSTRAINED_BY)
    engine.add_edge("tx_net_rev", "metric_total_rev", EdgeKind.COMPUTES)

    assert engine.is_acyclic()
    assert engine.node_count == 5
    assert engine.edge_count == 5

    trace = engine.trace_metric_lineage("metric_total_rev")
    assert trace.metric_node.value_preview == 1450000.0
    assert len(trace.upstream_sources) == 1
    assert len(trace.validations) == 1
    assert len(trace.assumptions) == 1
    assert trace.propagated_uncertainty.trust_grade in (TrustGrade.A_VERIFIED, TrustGrade.B_HIGH)
    assert trace.propagated_uncertainty.uncertainty_method == "quadrature_heuristic"
    assert trace.propagated_uncertainty.heuristic_range is not None
    low, high = trace.propagated_uncertainty.heuristic_range
    assert low < 1450000.0 < high
    assert "A1:E120" in trace.natural_language_proof
    assert "EUR/USD conversion fixed at 1.08" in trace.natural_language_proof
    assert "95% Sensitivity Interval" not in trace.natural_language_proof

    json_file = tmp_path / "graph.json"
    engine.save_json(json_file)
    reloaded = LineageGraphEngine.load_json(json_file)
    assert reloaded.node_count == 5
    assert "flowchart LR" in reloaded.to_mermaid()


def test_unvalidated_metric_with_unknown_uncertainty_never_receives_grade_a() -> None:
    engine = LineageGraphEngine()
    engine.add_node(
        GraphNode(
            node_id="metric_unvalidated",
            kind=NodeKind.METRIC,
            label="Unvalidated Count",
            value_preview=42,
            unit="rows",
            uncertainty=UncertaintyProfile(
                extraction_confidence=1.0,
                data_completeness=1.0,
                validation_pass_rate=None,
                epistemic_uncertainty_pct=None,
            ),
        )
    )
    trace = engine.trace_metric_lineage("metric_unvalidated")
    u = trace.propagated_uncertainty
    assert u.trust_grade == TrustGrade.C_MODERATE
    assert u.uncertainty_method == "unknown"
    assert u.heuristic_range is None
    assert u.composite_confidence_score is None
    assert any("capped at C" in c for c in u.caveats)
    assert any("unknown" in c.lower() for c in u.caveats)


def test_legacy_confidence_interval_95_migrates_compatibly_to_heuristic_range() -> None:
    """Backward compatibility: pre-redesign JSON payloads with confidence_interval_95 still deserialize."""
    legacy_payload = {
        "extraction_confidence": 0.99,
        "data_completeness": 1.0,
        "validation_pass_rate": 1.0,
        "epistemic_uncertainty_pct": 2.0,
        "confidence_interval_95": [98.0, 102.0],
        "trust_grade": "A",
    }
    profile = UncertaintyProfile.model_validate(legacy_payload)
    assert profile.heuristic_range == (98.0, 102.0)
    assert profile.uncertainty_method == "quadrature_heuristic"
    dumped = profile.model_dump(mode="json")
    assert dumped["heuristic_range"] == [98.0, 102.0]
    assert "confidence_interval_95" not in dumped
