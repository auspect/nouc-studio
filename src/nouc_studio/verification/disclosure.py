"""Explanation disclosure checks against a MetricLineageTrace.

This module checks whether a human-readable explanation discloses the computed
value, upstream sources, and uncertainty/caveat metadata. It is a deterministic
disclosure check, NOT an LLM judge or independent domain correctness proof.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from nouc_studio.graph.models import MetricLineageTrace, TrustGrade


class DisclosureAuditReport(BaseModel):
    """Result of verifying that an explanation discloses value, provenance, and uncertainty."""

    metric_id: str
    passed: bool
    value_disclosure_score: float = Field(ge=0.0, le=1.0)
    provenance_citation_score: float = Field(ge=0.0, le=1.0)
    uncertainty_disclosure_score: float = Field(ge=0.0, le=1.0)
    composite_disclosure_score: float = Field(ge=0.0, le=1.0)
    findings: list[str] = Field(default_factory=list)


def _path_basename(raw_path: str) -> str:
    norm = raw_path.replace("\\", "/").rstrip("/")
    return norm.split("/")[-1] if "/" in norm else norm


def audit_explanation_disclosure(
    trace: MetricLineageTrace,
    explanation_text: str | None = None,
) -> DisclosureAuditReport:
    """Verify that an explanation cites the computed value, upstream sources, and caveats."""
    text = explanation_text if explanation_text is not None else trace.natural_language_proof
    findings: list[str] = []

    expected_val = trace.metric_node.value_preview
    value_score = 1.0
    if isinstance(expected_val, (int, float)) and not isinstance(expected_val, bool):
        formatted_candidates = {
            str(expected_val),
            f"{float(expected_val):.1f}",
            f"{float(expected_val):.2f}",
            f"{float(expected_val):,.2f}",
            f"{float(expected_val):,.0f}",
        }
        if not any(cand in text for cand in formatted_candidates):
            value_score = 0.0
            findings.append(
                f"Metric value '{expected_val}' is not explicitly cited in the explanation."
            )

    prov_score = 1.0
    if trace.upstream_sources:
        cited_sources = sum(
            1
            for src in trace.upstream_sources
            if src.label.lower() in text.lower()
            or (src.coordinates and _path_basename(src.coordinates.file_path).lower() in text.lower())
        )
        prov_score = round(cited_sources / len(trace.upstream_sources), 4)
        if prov_score < 1.0:
            findings.append(
                f"Only {cited_sources}/{len(trace.upstream_sources)} upstream source artifacts are cited."
            )

    u = trace.propagated_uncertainty
    unc_score = 1.0
    uncertainty_keywords = (
        "uncertainty",
        "grade",
        "range",
        "unknown",
        "assumption",
        "caveat",
        "±",
        "incertitude",
    )
    if not any(kw in text.lower() for kw in uncertainty_keywords):
        unc_score = 0.0
        findings.append("Explanation omits uncertainty/trust-grade disclosure.")
    elif u.trust_grade in (TrustGrade.C_MODERATE, TrustGrade.D_LOW, TrustGrade.F_UNTRUSTED) and (
        u.caveats or u.assumptions
    ):
        normalized_text = re.sub(r"[^a-z0-9 ]", "", text.lower())
        mentioned = any(
            re.sub(r"[^a-z0-9 ]", "", item.lower())[:18] in normalized_text
            for item in [*u.assumptions, *u.caveats]
            if len(item) >= 5
        )
        if not mentioned:
            unc_score = 0.5
            findings.append(
                f"Metric has TrustGrade {u.trust_grade.value}, but specific caveats/assumptions were omitted."
            )

    composite = round(0.40 * value_score + 0.30 * prov_score + 0.30 * unc_score, 4)
    passed = composite >= 0.75 and value_score >= 0.8

    return DisclosureAuditReport(
        metric_id=trace.metric_node.node_id,
        passed=passed,
        value_disclosure_score=value_score,
        provenance_citation_score=prov_score,
        uncertainty_disclosure_score=unc_score,
        composite_disclosure_score=composite,
        findings=findings,
    )
