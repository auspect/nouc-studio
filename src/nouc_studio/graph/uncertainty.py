"""Honest heuristic uncertainty propagation across the calculation lineage graph."""

from __future__ import annotations

import math

from nouc_studio.graph.models import (
    GraphNode,
    NodeKind,
    TrustGrade,
    UncertaintyMethod,
    UncertaintyProfile,
)


def compute_trust_grade(
    extraction_confidence: float | None,
    data_completeness: float | None,
    validation_pass_rate: float | None,
    epistemic_uncertainty_pct: float | None,
) -> TrustGrade:
    """Assign a discrete heuristic TrustGrade (A-F) without inventing missing evidence.

    Missing validation or unknown uncertainty caps the grade at C (moderate) so
    uncorroborated figures are never presented as Grade A verified.
    """
    if extraction_confidence is not None and extraction_confidence < 0.4:
        return TrustGrade.F_UNTRUSTED
    if validation_pass_rate is not None and validation_pass_rate < 0.5:
        return TrustGrade.F_UNTRUSTED

    if (
        extraction_confidence is None
        or data_completeness is None
        or validation_pass_rate is None
        or epistemic_uncertainty_pct is None
    ):
        if data_completeness is not None and data_completeness < 0.7:
            return TrustGrade.D_LOW
        return TrustGrade.C_MODERATE

    epistemic_factor = max(0.0, 1.0 - (epistemic_uncertainty_pct / 100.0))
    composite = (
        0.30 * extraction_confidence
        + 0.25 * data_completeness
        + 0.25 * validation_pass_rate
        + 0.20 * epistemic_factor
    )

    if composite >= 0.92 and validation_pass_rate >= 0.98 and epistemic_uncertainty_pct <= 5.0:
        return TrustGrade.A_VERIFIED
    if composite >= 0.80 and validation_pass_rate >= 0.90:
        return TrustGrade.B_HIGH
    if composite >= 0.65:
        return TrustGrade.C_MODERATE
    if composite >= 0.45:
        return TrustGrade.D_LOW
    return TrustGrade.F_UNTRUSTED


def propagate_uncertainty(
    metric_node: GraphNode,
    upstream_nodes: list[GraphNode],
) -> UncertaintyProfile:
    """Propagate heuristic uncertainty from upstream sources, transforms, checks, and assumptions.

    Uses quadrature combination for configured relative terms when available, and
    keeps missing validation or missing uncertainty explicitly unknown.
    """
    extraction_scores: list[float] = (
        [metric_node.uncertainty.extraction_confidence]
        if metric_node.uncertainty.extraction_confidence is not None
        else []
    )
    completeness_scores: list[float] = (
        [metric_node.uncertainty.data_completeness]
        if metric_node.uncertainty.data_completeness is not None
        else []
    )
    validation_scores: list[float] = (
        [metric_node.uncertainty.validation_pass_rate]
        if metric_node.uncertainty.validation_pass_rate is not None
        else []
    )
    epistemic_terms: list[float] = (
        [metric_node.uncertainty.epistemic_uncertainty_pct]
        if metric_node.uncertainty.epistemic_uncertainty_pct is not None
        else []
    )
    assumptions: list[str] = list(metric_node.uncertainty.assumptions)
    caveats: list[str] = list(metric_node.uncertainty.caveats)

    for node in upstream_nodes:
        u = node.uncertainty
        if node.kind in (NodeKind.SOURCE_FILE, NodeKind.SOURCE_FRAGMENT):
            if u.extraction_confidence is not None:
                extraction_scores.append(u.extraction_confidence)
            if u.data_completeness is not None:
                completeness_scores.append(u.data_completeness)
        elif node.kind == NodeKind.VALIDATION_CHECK:
            if u.validation_pass_rate is not None:
                validation_scores.append(u.validation_pass_rate)
        elif (
            node.kind in (NodeKind.TRANSFORM, NodeKind.ASSUMPTION, NodeKind.NOTEBOOK_CELL)
            and u.data_completeness is not None
        ):
            completeness_scores.append(u.data_completeness)

        if u.epistemic_uncertainty_pct is not None:
            epistemic_terms.append(u.epistemic_uncertainty_pct)

        for item in u.assumptions:
            if item not in assumptions:
                assumptions.append(item)
        for item in u.caveats:
            if item not in caveats:
                caveats.append(item)
        if node.kind == NodeKind.ASSUMPTION and node.description and node.description not in assumptions:
            assumptions.append(node.description)

    min_extraction = round(min(extraction_scores), 4) if extraction_scores else None
    avg_completeness = (
        round(sum(completeness_scores) / len(completeness_scores), 4)
        if completeness_scores
        else None
    )
    val_pass_rate = (
        round(sum(validation_scores) / len(validation_scores), 4)
        if validation_scores
        else None
    )

    if val_pass_rate is None:
        note = "No row-level validation evidence attached; trust grade is capped at C."
        if note not in caveats:
            caveats.append(note)

    combined_epistemic_pct: float | None = None
    method: UncertaintyMethod = "unknown"
    heuristic_range = metric_node.uncertainty.heuristic_range

    if epistemic_terms:
        epistemic_squares = sum(term**2 for term in epistemic_terms)
        incompleteness_penalty_pct = (
            max(0.0, (1.0 - avg_completeness) * 25.0) if avg_completeness is not None else 0.0
        )
        extraction_penalty_pct = (
            max(0.0, (1.0 - min_extraction) * 30.0) if min_extraction is not None else 0.0
        )
        combined_epistemic_pct = round(
            math.sqrt(epistemic_squares + incompleteness_penalty_pct**2 + extraction_penalty_pct**2),
            2,
        )
        method = "quadrature_heuristic"
        if (
            heuristic_range is None
            and isinstance(metric_node.value_preview, (int, float))
            and not isinstance(metric_node.value_preview, bool)
        ):
            val = float(metric_node.value_preview)
            delta = abs(val) * (combined_epistemic_pct / 100.0)
            heuristic_range = (round(val - delta, 4), round(val + delta, 4))
    else:
        note = "Relative uncertainty is unknown; no heuristic range was synthesized."
        if note not in caveats:
            caveats.append(note)

    grade = compute_trust_grade(
        extraction_confidence=min_extraction,
        data_completeness=avg_completeness,
        validation_pass_rate=val_pass_rate,
        epistemic_uncertainty_pct=combined_epistemic_pct,
    )

    return UncertaintyProfile(
        extraction_confidence=min_extraction,
        data_completeness=avg_completeness,
        validation_pass_rate=val_pass_rate,
        epistemic_uncertainty_pct=combined_epistemic_pct,
        heuristic_range=heuristic_range,
        uncertainty_method=method,
        assumptions=assumptions,
        caveats=caveats,
        trust_grade=grade,
    )
