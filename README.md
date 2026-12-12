# Nouc Studio

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](pyproject.toml)

Nouc Studio is an auditable analysis and evidence compiler built on modern
**Marimo (`>=0.26.1`)** and **`marimo-export` (`>=0.3.0`)**. It turns local
files (CSV, Excel, Parquet, PDF, DOCX, PPTX, Markdown, source code) into a
self-contained reactive Marimo notebook with SHA-256 provenance, `rustworkx`
calculation lineage, Pointblank data QA, Monty invariant checks, hardened
read-only DuckDB SQL, and SHA-256 verified multi-state recordings.

`marimo-studio` has been **retired** from this repository because
`marimo-studio 0.4.2` hard-pins `marimo==0.25.2` and `marimo-export<0.3`,
blocking Marimo `0.26+` and `marimo-export 0.3+`. See the
[December 2026 redesign ADR](docs/redesign-2026-12.md) for the full design
rationale, measurements, and retired components.

**Status: prototype.** The generic planner produces row counts, additive totals,
and descriptive means. A business workflow such as "calculate net revenue
retention" still needs agreed rules, explicit implementation, and domain tests.

## Quick start (synthetic example)

From a source checkout with Python 3.12+ and [uv](https://docs.astral.sh/uv/):

```bash
uv sync --locked
uv run python examples/offline_walkthrough.py
uv run nouc run dist/public-example/app.py
```

The walkthrough reads six synthetic CSV rows in offline mode (zero LLM calls,
zero `.env` loading, zero leaked state files), builds a PEP 723 Marimo 0.26+
notebook (`app.py`), captures and cryptographically verifies a 3-state
`marimo-export 0.3+` recording (`baseline`, `downside`, `upside`) plus a
zero-CDN `file://` interactive HTML report (`app_offline_report.html`), checks
independent acceptance expectations (confirming counts and non-additive measures
stay invariant while scalable totals change), and runs the full verification
gate with `ty`.

Use `--skip-export` for faster local iteration (~15 s), or `--output <dir>`
when rerunning. With Pixi, use `pixi run example-build`, `pixi run app`,
`pixi run edit`, `pixi run export-app`, and `pixi run check-app`.

## Documentation

| Task | Guide |
| --- | --- |
| Read the first-principles redesign & empirical benchmarks | [December 2026 Redesign ADR](docs/redesign-2026-12.md) |
| Run examples, inspect recordings & browser checks | [Examples](examples/README.md) |
| Start a consumer project with Copilot or `AGENTS.md` agents | [New project](docs/new-project.md) |
| Understand the 5-stage pipeline, contracts, and security boundaries | [Architecture](docs/architecture.md) |
| Historical OpenUI boundary review (October 2026) | [Review dated 23 October 2026](docs/openui-review-2026-10.md) |
| Keep private data out of a public repository | [Public data and artifacts](docs/public-data.md) |
| Build or publish Python packages | [Publishing](docs/publishing.md) |
| Develop and verify changes | [Contributing](CONTRIBUTING.md) |

## Start your own project

Install `nouc-studio[verify]` in a `uv` project, then initialize agent
instructions explicitly:

```bash
uv run nouc init --agent copilot   # AGENTS.md + .github Copilot files + 4 skills
uv run nouc init --agent agents    # AGENTS.md + 4 skills (AGENTS.md-native tools & marimo pair)
```

Installing or importing `nouc-studio` never writes project files automatically.
The four bundled skills cover [lineage & QA](skills/nouc-lineage-analysis/SKILL.md),
[Marimo 0.26+ & `marimo-export`](skills/nouc-marimo-export/SKILL.md),
[desktop UX & screen design](skills/nouc-ux-design/SKILL.md), and
[workflow friction & adaptation](skills/nouc-workflow-adaptation/SKILL.md).

## Architecture at a glance

```mermaid
flowchart LR
    Files["Local files"] --> Ingest["1. Ingest & SHA-256 provenance"]
    Ingest --> Plan["2. Plan metrics (unified additivity & count rule)"]
    Plan --> Compute["3. Monty + Pointblank + rustworkx DAG"]
    Compute --> Notebook["4. Marimo 0.26+ app.py & typed exports"]
    Notebook --> Verify["5. Verification gate (marimo check, session, oracle, ruff, ty)"]
    Notebook --> Run["nouc run / nouc edit (native 3-tab UI + marimo pair)"]
    Notebook --> Export["nouc export (marimo-export 0.3+ Recording v1 + offline HTML)"]
    Notebook --> Browser["nouc check-browser (1440x900 & 1280x800 element-level gate)"]
```

Core CLI commands:

- `nouc build --need "..." --input <path> --output <dir> [--export --offline-html] [--checks acceptance.json]` — build, verify against independent Parquet/acceptance checks, and optionally record.
- `nouc run <app.py>` / `nouc edit <app.py>` — launch natively on Marimo 0.26+ (`--watch` in edit mode, ready for `marimo pair`).
- `nouc export <app.py> --output <dir> [--offline-html | --format html]` — capture verified multi-state recordings (`marimo-export 0.3+`) or static HTML snapshots.
- `nouc verify <app.py> [--ty] [--mak] [--checks acceptance.json] [--recording <dir>]` & `nouc verify-recording <dir>` — deterministic verification gates (independent numeric oracle, fail-closed `--mak`).
- `nouc check-browser <app.py> [--offline-html <file>] [--scenario <json>]` — zero-GPU desktop Chromium gate (1440×900 & 1280×800, element-level light & Shadow DOM overflow check; requires `playwright` / `[browser]` extra).
- `nouc friction {log,adapt,summary,audit-instructions}` — untracked project-local friction journal and workflow adaptation loop.
- `nouc ground --module <mod> --symbol <sym>` — live Python symbol inspection.
- `nouc models` — inspect active runtime mode and core Marimo versions.

## Models and configuration

The default runtime is **offline and deterministic** (`NOUC_DEFAULT_LLM_MODEL=offline`).
Optional cloud or self-hosted assumption enrichment requires installing the
`nouc-studio[llm]` extra (`pydantic-ai-slim[google]`, `google-genai`) and
setting a model identifier in `.env` (see [.env.example](.env.example)).
Legacy `INSIGHTS_DEFAULT_LLM_MODEL` remains recognized as a fallback.

## Verification and boundaries

```bash
uv run ruff check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run ty check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run pytest -v
```

- **Honest uncertainty**: Generic bounds are stored in `heuristic_range` with
  `uncertainty_method="quadrature_heuristic"` (or `"unknown"` when evidence is
  missing)—never mislabeled as statistical 95% confidence intervals (legacy
  `confidence_interval_95` JSON payloads deserialize compatibly). Unvalidated
  inputs (`validation_pass_rate=None`) are capped at `TrustGrade.C`.
- **Single hardened read-only SQL executor**: Both `nouc_studio.query` and
  generated notebooks share the exact same DuckDB validation and execution code
  with `enable_external_access=false`, `lock_configuration=true`, and pushed
  `limit(max_rows)`. Use OS/container isolation for multi-tenant untrusted
  deployments.
- **Privacy boundary**: The retired local/global failure-memory stores were
  removed, and the project-local `.nouc-studio/friction/` log is gitignored and
  excluded from builds and Python distributions. Still review all generated
  outputs before publishing (see [public data and artifacts](docs/public-data.md)).

Licensed under [Apache-2.0](LICENSE). Original attribution is retained in [NOTICE](NOTICE).
