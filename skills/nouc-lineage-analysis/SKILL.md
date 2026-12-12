---
name: nouc-lineage-analysis
description: >-
  Build auditable data ingestion, Rustworkx calculation lineage, Pointblank data
  quality checks, Pydantic Monty sandbox assertions, hardened read-only DuckDB
  SQL, and honest uncertainty reporting.
---

# Auditable Lineage & Evidence Analysis

## Core Contract

Every computed figure must be traceable to its inputs, checks, and assumptions:

1. **Provenance at Ingestion**: hash every source file (SHA-256) and record
   physical coordinates (Excel sheet/range, PDF/PPTX page/slide, Markdown/code
   line numbers) in `LineageGraphEngine` (`rustworkx.PyDiGraph`). Never silently
   substitute synthetic data when inputs are missing.
2. **Explicit Additivity & Scenarios**: do not sum non-additive columns (rates,
   percentages, latencies, unit prices, durations). Mark each metric with
   `scalable: bool` so scenario shocks never scale row counts or section counts.
3. **Data QA & Sandbox Invariants**: run Posit `pointblank` checks on ingested
   tables and evaluate formula expressions and domain invariants inside
   `MontySandboxRunner` (`pydantic-monty`, zero ambient host access). Replace
   generic smoke expressions with real assertions on computed metrics.
4. **Honest Uncertainty**:
   - Store generic sensitivity bounds in `heuristic_range` with explicit
     `uncertainty_method` (`"quadrature_heuristic"` or `"unknown"`). Never label
     heuristic bounds as statistical 95% confidence intervals.
   - Missing validation (`validation_pass_rate=None`) caps `TrustGrade` at `C`
     and emits an explicit caveat; never default missing checks to Grade A or a
     fallback confidence percentage.
5. **Hardened Read-Only SQL**: route interactive SQL exploration through a
   single bounded DuckDB executor (`enable_external_access = false`,
   `lock_configuration = true`, single statement only, blocking file-reading
   table functions and mutations).
6. **Clean Deliverable Boundary**: keep local agent state, logs, and credentials
   out of generated bundles (`evidence/` contains only lineage, traces, and QA).
