# How Nouc Studio works

Nouc Studio is an **auditable analysis and evidence compiler** targeting modern
**Marimo (`>=0.26.1`)** and **`marimo-export` (`>=0.3.0`)**. It combines a
deterministic 5-stage Python pipeline with concise agent instructions (`AGENTS.md`
and four focused skills). `marimo-studio` has been retired so core Marimo
backend upgrades are never blocked by Studio version pins.

For the full first-principles rationale, empirical measurements, retired
components, and evaluated alternatives, see the
[December 2026 redesign ADR](redesign-2026-12.md).

## From files to verified notebooks and recordings

| Stage | Behavior | Source |
| --- | --- | --- |
| `1_ingest` | Read supported files; persist normalized Parquet tables; record SHA-256 hashes, physical coordinates, AST symbols, and per-table scalable column policy; fail explicitly (`EmptyIngestionError`) unless `allow_demo_fallback=True` | [ingestion](../src/nouc_studio/ingestion/pipeline.py) |
| `2_plan` | Summarize up to three numeric columns ahead of record counts; enforce one unified additivity/count rule (`scalable=False` for all counts, unrecognized integers, rates, latencies, prices, and weights); leave unknown units empty (`""`); optionally add one LLM assumption when `[llm]` is installed | [planner](../src/nouc_studio/pipeline/planner.py) |
| `3_compute_and_qa` | Evaluate sums/means on raw column values inside `pydantic-monty` (for tables `<= 10,000` rows); run Pointblank data quality checks; connect sources, checks, assumptions, transforms, and metrics in a `rustworkx.PyDiGraph` | [runner](../src/nouc_studio/pipeline/runner.py) |
| `4_generate_notebook` | Write `evidence/*.json`, a self-contained PEP 723 Marimo 0.26+ `app.py` (embedding the verbatim canonical SQL executor from `query/executor.py`, HTML-escaped titles, 3-card wrapping hero layout, isolated tab state), and `recording.plan.yaml` | [notebook generator](../src/nouc_studio/notebook/generator.py) |
| `4b_export_recording` *(optional)* | Record verified multi-state snapshots (`baseline`, `downside`, `upside`) via `marimo-export 0.3+` over Host Protocol v1 (JSON + Apache Arrow IPC + SHA-256 digest), plus optional zero-CDN `file://` interactive HTML | [recorder](../src/nouc_studio/export/recorder.py) |
| `5_verify` | Run `marimo check --strict --format json`, isolated `marimo export session`, `ruff check`, independent Parquet recomputation & `--checks` numeric oracle in Monty, optional `ty`, fail-closed `--mak`, optional `marimo-export` SHA-256 verification, and deterministic explanation disclosure checks | [verification gate](../src/nouc_studio/verification/gate.py) |

The stages execute sequentially inside [`AnalysisPipeline`](../src/nouc_studio/pipeline/runner.py)
and emit `pipeline_report.json`. There are no hidden autonomous agent loops, no
shadow failure-memory databases, and no Studio JS build toolchain.

## Data contract and presentation paths

Every generated `app.py` computes authoritative state once and exposes a clean
variable contract:

- `metrics_summary` (`dict`): scenario shock, active trust filter, and audited metric payloads (`is_count`, `scalable`, `heuristic_range`, `uncertainty_method`, `trust_grade`, `primary_source`, `caveats`).
- `metrics_table` (`pl.DataFrame`): tabular summary for display or Arrow export.
- `active_dataset` (`pl.DataFrame`): selected table with `*_scenario` columns added **only** for columns approved by the unified additivity/count policy.
- `selected_trace` (`dict`): full `MetricLineageTrace` for the selected metric.
- `qa_table` (`pl.DataFrame`): Pointblank validation summary.

Three native presentation paths consume the exact same authoritative outputs:

1. **Native Marimo 0.26+ (`nouc run app.py` / `nouc edit app.py`)** — 3 desktop tabs (`Overview & scenarios`, `Lineage & quality`, `SQL explorer`), live `--watch` editing, and `marimo pair` compatibility with zero JS build wait.
2. **`marimo-export` 0.3+ recordings (`nouc export app.py`)** — lightweight SHA-256 verified JSON + Arrow recordings readable in Python (`read_recording_state`) without Marimo installed, or in JS via `@marimo-team/marimo-export`.
3. **Zero-CDN offline HTML (`nouc export --offline-html`)** — self-contained `file://` viewer generated from the verified recording showing hero cards, metrics table, QA summary, and selected proof across recorded states with zero external network requests.

## Interpreting lineage and uncertainty

[`LineageGraphEngine`](../src/nouc_studio/graph/engine.py) stores sources,
fragments, code symbols, transforms, validations, assumptions, notebook cells,
export artifacts, and metrics in a `rustworkx.PyDiGraph`. A source hash proves
byte identity, not domain truth; AST parsing records symbol locations without
executing ingested source code.

[`propagate_uncertainty`](../src/nouc_studio/graph/uncertainty.py) applies a
configured root-sum-square heuristic (`uncertainty_method="quadrature_heuristic"`)
and stores bounds in `heuristic_range` (never mislabeled as a 95% statistical
confidence interval; legacy serialized `confidence_interval_95` fields migrate
compatibly on load). Missing validation (`validation_pass_rate=None`) caps the
heuristic `TrustGrade` at `C` so unvalidated inputs cannot earn `A` or `B`.
Unsupported uncertainty stays `None` (`uncertainty_method="unknown"`).

## Security and execution boundaries

- **Single canonical read-only SQL executor**: [`query/executor.py`](../src/nouc_studio/query/executor.py)
  exports its exact `validate_readonly_sql` and `execute_readonly_sql` source
  verbatim into every generated `app.py`. It enforces single-statement
  `SELECT`/`WITH`/`SUMMARIZE`/`DESCRIBE` queries, blocks mutating/admin SQL and
  file/host functions (`read_*`, `glob`, `duckdb_extensions`, `system`, `shell`,
  etc.), configures in-memory DuckDB with `enable_external_access=false` and
  `lock_configuration=true`, and pushes `limit(max_rows)` into DuckDB before
  materializing to Polars. Multi-tenant untrusted deployments still require
  OS/container isolation.
- **Untracked local friction journal**: [`friction.py`](../src/nouc_studio/friction.py)
  writes workflow friction records exclusively to gitignored
  `.nouc-studio/friction/journal.jsonl`, rejects secret patterns, forbids
  incident-driven instruction edits, and is excluded from all builds and Python
  distributions.
- **Marimo `--sandbox` vs OS sandbox**: `--sandbox` isolates Python package
  dependencies per PEP 723; it is not an OS security boundary. Monty constrains
  only expressions evaluated through [`MontySandboxRunner`](../src/nouc_studio/verification/monty_sandbox.py).

## What verification establishes

| Check | Establishes | Does not establish alone |
| --- | --- | --- |
| `marimo check --strict` | Valid reactive DAG, no cycle/redefinition/parse errors | Business logic correctness |
| `marimo export session` (isolated) | Every notebook cell runs cleanly with 0 runtime errors | Interactive browser workflows |
| `NUMERIC_ORACLE` (`--checks`) | Independent Parquet recomputation matches `lineage_traces.json` and caller-supplied acceptance expectations pass | Policies absent from `--checks` |
| `ruff check` & `ty check` | Static lint and type safety | Domain semantics |
| `mak verifier` (`--mak`, fail-closed) | External Marimo static hygiene rules pass when installed | Visual layout |
| `marimo-export` SHA-256 `verify()` | Recording integrity and multi-state reproducibility | Upstream data truth |
| `nouc check-browser` (`[browser]`) | Real DOM rendering, element-level overflow (light + Shadow DOM), reactivity, tab retention, SQL blocking, and air-gapped offline HTML at 1440×900 & 1280×800 | Exhaustive cross-OS behavior |
