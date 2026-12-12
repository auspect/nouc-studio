# Run the public examples

These examples exercise the redesigned Marimo 0.26+ pipeline, verified
`marimo-export 0.3+` recordings, and a strict UI evidence boundary. They use
synthetic data and need no model API key. Run commands from a source checkout
after `uv sync --locked`; these scripts are not installed in the wheel.
The [working brief](BRIEF.md) records scope, units, and acceptance conditions.

## 1. Build, record, and verify the walkthrough app

```bash
uv run python examples/offline_walkthrough.py
```

The script reads only `sample_bundle/quarterly_financials.csv`, disables `.env`
loading, forces `NOUC_DEFAULT_LLM_MODEL=offline`, and refuses to overwrite an
existing output directory:

```bash
uv run python examples/offline_walkthrough.py --output dist/public-example-rerun
uv run python examples/offline_walkthrough.py --output dist/public-example-fast --skip-export
```

The default output is `dist/public-example/`. A successful run verifies:

| Figure | Baseline (`0%`) | Downside (`-10%`) | Upside (`+10%`) |
| --- | ---: | ---: | ---: |
| Input rows (`scalable=False`) | `6` | `6` | `6` |
| Sum of synthetic revenue (`scalable=True`) | `691,900` | `622,710` | `761,090` |
| Sum of synthetic operating cost (`scalable=True`) | `252,100` | `226,890` | `277,310` |

The CSV names these columns `revenue` and `operating_cost` without currency
metadata, so the generic planner leaves `unit` empty (`""`) rather than
inventing a fake unit; a domain implementation must supply units explicitly.
`latency_ms` mean is descriptive, not a pooled percentile, and neither
`latency_ms` nor any discrete count column is scaled in `metrics_summary` or
`active_dataset`.

| Artifact | Purpose |
| --- | --- |
| `app.py` | Self-contained PEP 723 Marimo 0.26+ notebook (0 `mak verifier` diagnostics) |
| `data/*.parquet` | Normalized ingested tables |
| `evidence/lineage_graph.json`, `evidence/lineage_traces.json`, `evidence/qa_report.json` | SHA-256 provenance DAG, metric traces, and Pointblank QA checks |
| `recording.plan.yaml` | Declarative `marimo-export` plan (`baseline`, `downside`, `upside`) |
| `recording/` | SHA-256 verified `marimo-export 0.3+` Recording v1 (JSON + Apache Arrow IPC) |
| `app_offline_report.html` | Zero-CDN `file://`-openable interactive HTML viewer built from `recording/` |
| `pipeline_report.json` | Build stage timings, warnings, verification gate, and recording metadata |
| `example_verification.json` | Independent `nouc verify --ty --recording` report |

No failure-memory snapshots or `.insights/` files are created. Keep generated
`dist/` artifacts local (see [public data](../docs/public-data.md)).

## Open natively in Marimo 0.26+ or offline HTML

```bash
# Serve natively on Marimo 0.26+ (zero Studio build step)
uv run nouc run dist/public-example/app.py

# Edit live with --watch (compatible with `marimo pair`)
uv run nouc edit dist/public-example/app.py

# Verify the recording independently without launching Marimo
uv run nouc verify-recording dist/public-example/recording

# Run the versioned desktop browser acceptance check (1440x900 & 1280x800, element-level overflow)
uv run --with playwright nouc check-browser dist/public-example/app.py \
  --offline-html dist/public-example/app_offline_report.html \
  --expect-baseline "691,900" --expect-shocked "761,090" --expect-invariant "6 rows"
```

Or open `dist/public-example/app_offline_report.html` directly in any desktop
browser via `file://` with no Python server and no internet access.

## 2. Select a metric without supplying its value (`ui_contract.py`)

```bash
uv run python examples/ui_contract.py
uv run python examples/ui_contract.py --traces dist/public-example/evidence/lineage_traces.json
```

The first command uses an intentionally incomplete synthetic trace (grade `F`,
`heuristic_range: null`, `uncertainty_method: "unknown"`, explicit caveat). The
second resolves the first metric from the walkthrough's backend traces. Unknown
components, unknown/duplicate metric IDs, extra fields, and caller-supplied
values or grades are rejected.

## Multimodal synthetic fixtures

The `sample_bundle/`, `demo_2_clinical_biotech/`, and `demo_3_ai_infra_finops/`
fixtures provide synthetic tabular, Markdown, and Python files for testing
multimodal ingestion (`uv run nouc build --need "..." --input examples/sample_bundle --output dist/sample-app`).
Their filenames and figures are synthetic teaching material.

## Verification recorded on 2026-12-12

Verified on Windows 11 with Python 3.14.7, **Marimo 0.26.1**, and
**`marimo-export 0.3.0`** (CPU-only, no `marimo-studio` installed):

- **Walkthrough (`--skip-export`)**: `15.85 s` internal (`19.54 s` wall), `8` files / `396,573 B`.
- **Walkthrough (with 3-state recording + offline HTML + `ty`)**: `34.42 s` internal (`19.11 s` recording), `15` recording files / `203,994 B` (`24` files / `618,060 B` total), SHA-256 verified.
- **`mak verifier --conseils --json` (optional external CLI)**: `0` errors, `0` warnings, `0` advices (`18` cells passing `--sandbox=uv`).
- **Live desktop Chromium (`nouc check-browser`, `1440×900` & `1280×800`, `--disable-gpu`)**: `0` console errors, `0` page errors, `0` element-level horizontal clipping/overflow across light DOM and open Shadow DOM (3-card wrapping hero layout), `+10%` slider updated revenue `691,900` → `761,090` while row count stayed `6 rows`, Lineage & quality tab rendered Mermaid SVGs + SHA-256 proof, SQL explorer rejected `SELECT * FROM read_csv('secret.csv')` and stayed on the SQL tab after editing.
- **Offline HTML (`file://` in Chromium with external network blocked)**: `0` external requests, `0` console/page errors, `0` element overflow, interactive `<select>` switched cleanly across `baseline` (`691,900`), `upside` (`761,090`), and `downside` (`622,710`) with QA table and calculation proof visible.
- **Not tested**: macOS (not in CI), GPU workloads, optional `[llm]` API calls, and `@marimo-team/marimo-export` npm viewer. See [December 2026 Redesign ADR](../docs/redesign-2026-12.md).
