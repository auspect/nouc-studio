# How Nouc Studio works

Nouc Studio is an **auditable analysis and evidence compiler** targeting modern
**Marimo (`>=0.26.1`)** and **`marimo-export` (`>=0.3.0`)**. It combines a
deterministic 5-stage Python pipeline with concise agent instructions (`AGENTS.md`
and three focused skills). `marimo-studio` is strictly optional and decoupled
from the core runtime so Marimo backend upgrades are never blocked by Studio's
version pins.

For the full first-principles rationale, empirical measurements, retired
components, and evaluated alternatives, see the
[December 2026 redesign ADR](redesign-2026-12.md).

## From files to verified notebooks and recordings

| Stage | Behavior | Source |
| --- | --- | --- |
| `1_ingest` | Read supported files; persist normalized Parquet tables; record SHA-256 hashes, physical coordinates, and AST symbols; fail explicitly (`EmptyIngestionError`) unless `allow_demo_fallback=True` | [ingestion](../src/nouc_studio/ingestion/pipeline.py) |
| `2_plan` | Count rows; summarize up to three numeric columns; mark `scalable: bool` explicitly so counts/rates/ratios are never scaled by scenario shocks; optionally add one LLM assumption only when `[llm]` is installed and configured (surfacing warnings on failure) | [planner](../src/nouc_studio/pipeline/planner.py) |
| `3_compute_and_qa` | Execute planned formulas in `pydantic-monty`; run Pointblank data quality checks; connect sources, checks, assumptions, transforms, and metrics in a `rustworkx.PyDiGraph` | [runner](../src/nouc_studio/pipeline/runner.py) |
| `4_generate_notebook` | Write `evidence/*.json`, a self-contained PEP 723 Marimo 0.26+ `app.py` (with `with app.setup:`, `@app.function`, native `mo.stat`/`mo.ui.tabs`/`mo.mermaid`, zero CDNs, zero unescaped `mo.Html`), and `recording.plan.yaml` | [notebook generator](../src/nouc_studio/notebook/generator.py) |
| `4b_export_recording` *(optional)* | Record verified multi-state snapshots (`baseline`, `downside`, `upside`) via `marimo-export 0.3+` over Host Protocol v1 (JSON + Apache Arrow IPC + SHA-256 digest), plus optional zero-CDN `file://` interactive HTML | [recorder](../src/nouc_studio/export/recorder.py) |
| `5_verify` | Run `marimo check --strict --format json`, isolated `marimo export session`, `ruff check`, real metric assertions in Monty, optional `ty`, optional external `mak verifier`, optional `marimo-export` SHA-256 verification, and deterministic explanation disclosure checks | [verification gate](../src/nouc_studio/verification/gate.py) |

The stages execute sequentially inside [`AnalysisPipeline`](../src/nouc_studio/pipeline/runner.py)
and emit `pipeline_report.json`. There are no hidden autonomous agent loops, no
shadow failure-memory databases, and no mandatory frontend build toolchain.

## Data contract and optional presentation layers

Every generated `app.py` computes authoritative state once and exposes a clean
variable contract:

- `metrics_summary` (`dict`): scenario shock, active trust filter, and audited metric payloads (including `scalable`, `heuristic_range`, `uncertainty_method`, `trust_grade`, `primary_source`, `caveats`).
- `metrics_table` (`pl.DataFrame`): tabular summary for display or Arrow export.
- `active_dataset` (`pl.DataFrame`): currently selected ingested table.
- `selected_trace` (`dict`): full `MetricLineageTrace` for the selected metric.
- `qa_table` (`pl.DataFrame`): Pointblank validation checks.

Because the notebook owns computation and data contracts, **four presentation
paths** consume the exact same authoritative outputs without duplicating logic:

1. **Native Marimo 0.26+ (`nouc run app.py` / `nouc edit app.py`)** — 3 desktop tabs (`Overview & scenarios`, `Lineage & quality`, `SQL explorer`), live `--watch` editing, and `marimo pair` compatibility with zero JS build wait.
2. **`marimo-export` 0.3+ recordings (`nouc export app.py`)** — lightweight SHA-256 verified JSON + Arrow recordings readable in Python (`read_recording_state`) without Marimo installed, or in JS via `@marimo-team/marimo-export`.
3. **Zero-CDN offline HTML (`nouc export --offline-html`)** — self-contained `file://` report generated directly from the verified recording with client-side scenario switching and zero external network requests.
4. **Optional `marimo-studio` (`nouc studio app.py`)** — strictly external adapter in [`studio_adapter.py`](../src/nouc_studio/studio_adapter.py) with zero top-level import; never required by core and never permitted to pin `marimo`.

## Interpreting lineage and uncertainty

[`LineageGraphEngine`](../src/nouc_studio/graph/engine.py) stores sources,
fragments, code symbols, transforms, validations, assumptions, notebook cells,
export artifacts, and metrics in a `rustworkx.PyDiGraph`. A source hash proves
byte identity, not domain truth; AST parsing records symbol locations without
executing ingested source code.

[`propagate_uncertainty`](../src/nouc_studio/graph/uncertainty.py) applies a
configured root-sum-square heuristic (`uncertainty_method="quadrature_heuristic"`)
and stores bounds in `heuristic_range` (never mislabeled as a 95% statistical
confidence interval). Missing validation (`validation_pass_rate=None`) caps the
heuristic `TrustGrade` at `C` so unvalidated inputs cannot earn `A` or `B`.
Unsupported uncertainty stays `None` (`uncertainty_method="unknown"`).

## Security and execution boundaries

- **Hardened read-only SQL explorer**: Both [`query/executor.py`](../src/nouc_studio/query/executor.py)
  and the generated notebook's `run_readonly_sql` enforce single-statement
  `SELECT`/`WITH`/`DESCRIBE`/`SHOW` queries, block mutating/admin SQL and
  file/network table functions (`read_csv`, `read_parquet`, `read_json`,
  `read_text`, `glob`, `getenv`, etc.), and configure an in-memory DuckDB
  connection with `SET enable_external_access = false` and
  `SET lock_configuration = true`. This blocks accidental file or network reads
  from the SQL box; multi-tenant untrusted deployments still require OS/container
  isolation.
- **No leaked failure memory**: The legacy dual-tier `.insights/memory/` and
  `~/.nouc-studio/memory/` stores and `adaptive_memory_snapshot.json` were
  removed. No global cross-project episodes can enter a build output.
- **Marimo `--sandbox` vs OS sandbox**: `--sandbox` isolates Python package
  dependencies per PEP 723; it is not an OS security boundary. Monty constrains
  only expressions evaluated through [`MontySandboxRunner`](../src/nouc_studio/verification/monty_sandbox.py).

## What verification establishes

| Check | Establishes | Does not establish alone |
| --- | --- | --- |
| `marimo check --strict` | Valid reactive DAG, no cycle/redefinition/parse errors | Business logic correctness |
| `marimo export session` (isolated) | Every notebook cell runs cleanly with 0 runtime errors | Interactive browser workflows |
| `ruff check` & `ty check` | Static lint and type safety | Domain semantics |
| `mak verifier --conseils` *(optional external)* | Marimo agent best-practice hygiene (`0` errors, warnings, conseils) | Visual layout |
| `marimo-export` SHA-256 `verify()` | Recording integrity and multi-state reproducibility | Upstream data truth |
| Pointblank QA & Monty assertions | Configured table checks and metric bounds pass | Unspecified business policies |
| Desktop browser acceptance | Real DOM rendering, reactivity, SQL blocking, and layout at 1440×900 & 1280×800 | Exhaustive cross-OS behavior |
