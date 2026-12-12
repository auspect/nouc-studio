# First-Principles Redesign: Marimo 0.26+ Core, `marimo-export 0.3+`, and Retired `marimo-studio` (2026-12-12)

This Architecture Decision Record documents the from-scratch platform redesign
of `nouc-studio` on modern **Marimo (`>=0.26.1`)** and **`marimo-export`
(`>=0.3.0`)**, retiring `marimo-studio` frankly rather than maintaining a
version-pinned or dormant Studio adapter.

It is written to be challenged: every claim distinguishes **empirically
verified** measurements, **deduced** properties, **untested** environments, and
**open scope** left for future iterations.

---

## 1. Diagnosis

### What `nouc-studio` previously tried to do
Before this redesign, `nouc-studio` coupled two conflicting responsibilities:
1. A deterministic Python analysis compiler turning local files (CSV, Excel,
   Parquet, PDF, DOCX, PPTX, Markdown, source code) into provenance-tracked
   metrics (`rustworkx` lineage DAG, Pointblank QA, Monty checks, DuckDB SQL).
2. A heavy `marimo-studio` frontend compiler wrapped in a dual-tier DuckDB/JSONL
   failure-memory database, 7 overlapping skills, and a 1,437-line custom HTML/JS
   view generator.

### Structural flaws that forced a redesign from scratch

| Flaw in previous design | Empirical evidence | Why patching was insufficient |
| --- | --- | --- |
| **Hard Marimo version pin from `marimo-studio`** | `marimo-studio==0.4.2` (latest release as of Dec 2026) hard-pins `marimo==0.25.2` and `marimo-export<0.3,>=0.2.2`. Verified with `uv pip compile --python 3.13`: `marimo>=0.26.0` + `marimo-studio==0.4.2` is **mathematically unsatisfiable**. | Keeping `marimo-studio` in core—or even as an optional extra in `pyproject.toml`—blocks Marimo `0.26.1+` (Host Protocol v1, faster startup, built-in `marimo pair`, lazy tables, cache pruning) and `marimo-export 0.3+`. |
| **Frontend build latency & Windows path fragility** | Production experience with multi-view `marimo-studio 0.4.2` notebooks showed 66–90 s per view build, Windows `MAX_PATH` failures unless `MARIMO_STUDIO_STATE_DIR` was shortened, Svelte/React hydration pitfalls, and 21–22 MB / ~260-file zero-python Studio exports. Baseline warm walkthrough on 6 CSV rows took **56.41 s** (116.27 s cold). | The JS view build sat directly on the critical path of every analysis run even when native Marimo or a lightweight recording already met the user's need. |
| **Generated notebook hygiene violations** | Running external `mak verifier --conseils --json` on the pre-redesign generated `app.py` flagged **13 diagnostics**: 4 warnings (`AG304` unescaped `mo.Html`) and 9 advices (6× `AG204` up to 43 private variables per cell, 2× `AG207` cells up to 157 lines, 1× `AG109` broad exception catch). | The 1,437-line string template treated Marimo as a wrapper for raw HTML instead of idiomatic `with app.setup:`, pure `@app.function` helpers, and native widgets. |
| **Prose failure memory leaked privacy & failed reliability** | `AdaptiveMemoryStore` (574 LOC) seeded 13 stale rules (`verified=True` by default) that did not prevent real regressions, while copying both **local and global** memory episodes into `adaptive_memory_snapshot.json` inside every build output. | A passive prose database is both a privacy leak and an unverified cache. Invariants must be enforced by executable gates, paired with a privacy-safe local friction adaptation loop. |
| **Epistemic, verification, and security defects** | (a) Heuristic quadrature bounds were stored in `confidence_interval_95` and UI cards fell back to a fabricated `98%` score; (b) unvalidated source nodes defaulted to `validation_pass_rate=1.0`, awarding `TrustGrade.A`; (c) scenario shocks scaled counts and non-additive columns; (d) `nouc verify` ran a tautological `1 + 1 == 2` Monty check; (e) duplicated SQL filters diverged and left DuckDB file readers reachable. | Defects were embedded across data models, planner heuristics, and duplicated SQL code. |
| **Dependency bloat** | Core `.venv` installed **135 packages** including `marimo-studio`, `wigglystuff` (which deep-copies large state objects), `ipython`, `ipywidgets`, `loro`, `tree-sitter`, `pydantic-ai-slim`, and `google-genai`, even though core execution is offline and deterministic. | Core dependencies needed to shrink to the exact deterministic compiler, with optional extras (`[verify]`, `[browser]`, `[llm]`, `[extraction]`). |

---

## 2. Architecture Chosen & Options Rejected

### Core principle: **Compute Once in Marimo 0.26+, Present Everywhere**

1. **Evidence Core (`graph/`, `ingestion/`, `query/`, `pipeline/`, `verification/`)**:
   - SHA-256 provenance ingestion (`EmptyIngestionError` on empty inputs unless
     `allow_demo_fallback=True`).
   - Honest uncertainty (`heuristic_range`, `uncertainty_method="quadrature_heuristic"|"unknown"`,
     `validation_pass_rate=None` on unvalidated nodes capping `TrustGrade` at `C`),
     with backward-compatible deserialization of legacy `confidence_interval_95`
     JSON payloads into `heuristic_range`.
   - **Single additivity & count rule** (`pipeline/planner.py`, persisted in
     `lineage_graph.json` and consumed identically by `active_dataset` in `app.py`):
     non-additive measures (`rate`, `ratio`, `pct`, `latency`, `duration`, `price`,
     `weight`, `score`, percentiles) and **detected count columns** (explicit count
     names such as `customers`, `orders`, `visitors_total`, `headcount`,
     `enrolled_patients`, `monthly_requests_k`, `count`, `rows`, plus unrecognized
     integer or non-negative whole-number float columns lacking a continuous/monetary
     magnitude name) receive `scalable=False` and are kept fixed in metrics and
     `active_dataset`. Fractional means of count columns preserve decimals (e.g.,
     `122.67 count`) while whole-number totals display as integers. Unspecified
     units remain `""` rather than inventing `"total"` or `"avg"`.
   - **Single canonical read-only DuckDB SQL executor** (`query/executor.py`):
     `export_standalone_readonly_sql_source()` embeds the exact byte-for-byte
     `validate_readonly_sql` and `execute_readonly_sql` source into every
     generated `app.py`. Enforces single-statement `SELECT`/`WITH`/`SUMMARIZE`/`DESCRIBE`,
     blocks mutating/admin SQL and file/host functions (`read_*`, `glob`,
     `duckdb_extensions`, `system`, `shell`, etc.), locks DuckDB with
     `enable_external_access=false` + `lock_configuration=true`, and pushes
     `relation.limit(max_rows)` into DuckDB before Polars materialization so
     `SELECT * FROM range(10000000000)` returns 500 rows in <1 ms.
   - **Non-tautological numeric verification (`verification/gate.py`)**:
     - Monty evaluates real `round(sum(values), 4)` and `round(sum(values) / len(values), 4)`
       from raw column values (tables `<= 10,000` rows).
     - `VerificationStage.NUMERIC_ORACLE` independently reads `data/*.parquet`,
       recomputes baseline counts/sums/means, and verifies every recorded metric in
       `evidence/lineage_traces.json` via Monty (`abs(recorded - recomputed) <= tol`).
     - `nouc build --checks <json>` and `nouc verify --checks <json>` check
       caller-supplied `AcceptanceCheck` expectations against baseline traces and
       `marimo-export` scenario states, failing nonzero on any mismatch or missing target.
       `nouc verify <app.py>` automatically detects a sibling `recording/recording.json`
       when `--recording` is omitted (so `pixi run check-app` validates both scenario
       acceptance checks and recording SHA-256 digests), while still failing closed if
       non-baseline checks exist without any recording.
     - Explicit `--mak` fails closed (exit 1) when `mak` is absent from `PATH`.

2. **Idiomatic Marimo 0.26+ Notebook Compiler (`notebook/generator.py`, `notebook/runner.py`)**:
   - Emits self-contained PEP 723 `app.py` targeting `marimo>=0.26.1` with zero
     CDNs, zero unescaped `mo.Html`, HTML-escaped titles/objectives, `with app.setup:`,
     pure `@app.function` helpers, and short `@app.cell` blocks.
   - Desktop UX hierarchy (`skills/nouc-ux-design/SKILL.md`): leads with up to 3
     analytical hero `mo.stat` cards (never `"6 rows"` as card #1) inside a
     wrapping `mo.hstack(..., wrap=True)` container with concise captions so zero
     elements clip at `1280×800` or `1440×900`.
   - Publishes typed exports (`metrics_summary`, `metrics_table`, `active_dataset`,
     `selected_trace`, `qa_table`) consumed identically by native `nouc run`,
     `nouc edit` (`--watch`, `marimo pair`), and `marimo-export`.
   - Isolates `workspace_nav` (`mo.ui.tabs`) in a zero-dependency cell so reactive
     edits inside a tab never reset the active tab back to Overview.

3. **Lightweight Verified Multi-State Export (`export/recorder.py`)**:
   - Uses **`marimo-export 0.3.0`** over Marimo 0.26+'s **Host Protocol v1**
     (`marimo-export` has zero `marimo` dependency and zero `marimo` version pin).
   - Records `baseline` (`0%`), `downside` (`-10%`), and `upside` (`+10%`)
     snapshots into a SHA-256 content-addressed Recording v1 directory
     (`recording.json`, `states/<sha256>.json`, `media/<sha256>` for JSON and
     Apache Arrow IPC streams). `recording.plan.yaml` intentionally sets
     `outputs: []` and `widgets: []` so recordings stay compact (~200 KiB) and
     focused on typed data contracts rather than serialized DOM trees.
   - Optionally renders `app_offline_report.html`: a lightweight, hand-rendered,
     zero-CDN `file://` viewer displaying hero cards, full audited metrics table,
     Pointblank QA table, and selected calculation proof per recorded state (not
     a full interactive lineage graph or SQL console—use `nouc run` for those).
   - **Upstream `marimo-export 0.3.0` Linux `--replace` quirk handled**: on Linux
     systems with `libacl.so.1`, `marimo-export 0.3.0`'s `_posix_acl` hashes raw
     `acl_copy_ext` buffers containing uninitialized heap/padding bytes, causing
     `destination_changed` false positives when replacing an existing directory
     after heap activity. `record_notebook_states(..., replace=True)` stages into
     a fresh sibling directory, verifies SHA-256 integrity first, and swaps
     atomically with rollback on error.

4. **Versioned Desktop Browser Gate (`verification/browser.py`, `nouc check-browser`)**:
   - Zero-GPU headless Chromium verifier exercising `1440×900` and `1280×800`
     viewports with **element-by-element horizontal overflow detection** across
     both light DOM and open Shadow DOM roots (catching clipped cards even when
     `documentElement.scrollWidth == window.innerWidth`), notch-by-notch slider
     stepping, tab retention, SQL blocking, and air-gapped `file://` offline HTML.

5. **Retired `marimo-studio` (Frank Decision)**:
   - `marimo-studio` is **retired completely** from `nouc-studio`: no core
     dependency, no optional extra, no dormant `nouc studio` command, and no
     `studio_adapter.py`. Keeping an untested fallback adapter while
     `marimo-studio 0.4.2` cannot co-install with `marimo>=0.26.1` creates false
     promises and maintenance overhead.

### Redesigned Workflow Adaptation Loop (`src/nouc_studio/friction.py`, `nouc friction`)

Replacing the retired `AdaptiveMemoryStore` required rethinking how an agent
improves its own workflow in a **public Python package** whose consumers analyze
private local data:

| Aspect | What was kept | What was changed for `nouc-studio` (and why) |
| --- | --- | --- |
| **Signal triage** | Strict separation between repeatable workflow **irritants** and external **incidents** (outages/environment limits never mutate instructions). | Enforced in Python (`record_adaptation` raises `ValueError` if an incident targets `instruction` or `skill`, and `environment` causes cannot be logged as `irritant`). Added `origin="review"` alongside `user` and `agent`. |
| **Escalation ladder** | Smallest effective adaptation layer (`none` → `skill` → `instruction` → `check`/`code`), explicit user approval before editing instructions/skills, recording `rejected` proposals so agents do not repeat them, and promoting prose to executable checks on recurrence. | Replaced custom hook/wiki layers with `nouc verify`, `nouc check-browser`, `pytest`, and `nouc ground` (portable across any consumer repo or IDE). `nouc friction summary --strict` exits `1` whenever recurring patterns remain under `promote_to_check` without an applied executable `check`/`code` adaptation, and detects ineffective prose adaptations followed by recurrence. |
| **Storage & privacy** | Lightweight append-only JSONL (no DuckDB/Rustworkx database). | Stored by default in a **project-local, gitignored** path (`.nouc-studio/friction/journal.jsonl` with `.nouc-studio/friction/.gitignore = "*"`), with an optional `NOUC_FRICTION_JOURNAL` env override to share one local file outside Git across multiple worktrees. Blocked from wheels/sdists in `scripts/release.py`, never copied into `nouc build` outputs, and guarded by a secret-pattern validator. Only clean generic adaptations (tests, code, concise English instructions) enter Git. |
| **Instruction hygiene** | Always-loaded instruction line budget (80 lines for `AGENTS.md`). | Built directly into the CLI (`nouc friction audit-instructions`, exit 1 if over budget) and enforced in `.github/workflows/ci.yml` instead of a standalone workspace script that breaks inside wheel installs. |

### Options Considered and Rejected

| Option | Verdict | Why rejected |
| --- | --- | --- |
| **A. Keep `marimo-studio` as a `[studio]` extra or dormant adapter** | **Rejected** | `marimo-studio==0.4.2` pins `marimo==0.25.2` and `marimo-export<0.3`, which is solver-incompatible with `marimo>=0.26.1`. A dormant adapter without generated Studio views or live tests misleads users. |
| **B. Keep `AdaptiveMemoryStore` without global snapshots** | **Rejected** | Seeded prose rules drifted stale and failed to prevent regressions; replaced by executable gates + the untracked `nouc friction` adaptation loop. |
| **C. Replace Marimo UI with an OpenUI / custom React SPA** | **Rejected** | Reintroduces the frontend build, bundling, and hydration complexity we are removing. |
| **D. Rely solely on `marimo export html` instead of `marimo-export`** | **Rejected as primary** | Single-state static HTML lacks multi-state typed JSON/Arrow contracts and SHA-256 verification. Still available via `nouc export --format html`. |

### Open Scope (Not Yet Redesigned in This PR)

- **Brief-driven calculation core**: This PR redesigns the Marimo platform,
  additivity/count rules, numeric oracle verification (`--checks`), single SQL
  executor, desktop browser gate, and workflow adaptation loop, while retaining
  the generic exploratory 3-column planner in `nouc build --need`. Feeding an
  explicit structured domain brief (custom metric formulas, explicit units,
  exclusions, populations, and optional volume-scenario opt-in) directly into
  `nouc build` remains an open next-step design choice.

---

## 3. Vertical Slice Proof & Empirical Measurements

> **Comparison caveats**:
> 1. Baseline (`main`) timings included building 3 `marimo-studio` JS views on
>    every run; redesigned timings build a native Marimo 0.26+ notebook (0 Studio
>    views) with or without a 3-state `marimo-export` recording. These are
>    intentionally different deliverables.
> 2. Local measurements ran on **Windows 11 / Python 3.14.7** (GitHub Actions CI
>    runs Python `3.12` and `3.13` on `ubuntu-24.04` and `windows-2025`;
>    `pixi.toml` specifies `python >=3.12,<3.14`).

| Metric | Before redesign (`main`) | After redesign (`auspect/refonte-marimo`) |
| --- | ---: | ---: |
| Core `marimo` / `marimo-export` | `0.25.2` / `0.2.2` | **`0.26.1` / `0.3.0`** |
| Lockfile / installed `.venv` packages | `185` locked / `135` installed | **`115` locked** (incl. optional `[browser]`) / **`92` installed** (-31.9%) |
| Warm walkthrough (build + `ty` gate, no export) | `56.41 s` (`116.27 s` cold; incl. 3 Studio views) | **~15 s** internal (`8` files / ~396 KiB) |
| Warm walkthrough + 3-state `marimo-export` + offline HTML + `ty` + acceptance checks | N/A | **`35.56 s`** internal (`19.78 s` recording), **`15` files / ~222 KiB** recording |
| External `mak verifier --conseils --json` on generated `app.py` | **13 diagnostics** (4 `AG304` warnings, 9 advices) | **0 diagnostics** (`0` errors, `0` warnings, `0` advices; 18 cells passing `--sandbox=uv`) |
| Scenario shock on detected counts (`customers`, `orders`, `visitors_total`, `headcount`, `enrolled_patients`, `monthly_requests_k`, whole-number floats) | Scaled counts alongside monetary totals | **Fixed (`scalable=False`)** in metrics AND `active_dataset`; fractional count means preserve decimals (`122.67 count`); `latency_ms` never scaled |
| Numeric oracle, `--checks`, & `--mak` | Tautological `1 + 1 == 2`; `--mak` exited 0 on SKIP | Independent Parquet recomputation + `--checks` JSON fail on tampered/wrong figures; `--mak` exits 1 if `mak` missing |
| SQL hardening & `range(1e10)` | Dual implementations; `.pl().head(500)` materialized first | Single verbatim source (`export_standalone_readonly_sql_source`); `SELECT * FROM range(10000000000)` returns 500 rows in **<1 ms** |
| Desktop browser gate (`nouc check-browser`, `1440×900` & `1280×800`, `--disable-gpu`) | Unversioned; page-level `scrollWidth` missed clipped 4th card | **Versioned command & tests**: fails on intentionally clipped `nowrap` cards at `1280×800`; passes with **0 clipped/overflowing elements** across light + Shadow DOM on fixed 3-card layout, slider `+10%`, Lineage tab, SQL block + tab persistence, and `file://` offline HTML (0 external requests) |
| Windows `MAX_PATH` (`LongPathsEnabled=0`) | Studio failed above ~110 chars | `marimo-export 0.3.0` passed at **156 chars**, failed at **245 chars** (safe ceiling ~170 chars) |

---

## 4. What Was Removed vs Kept

### Removed (and why)
| Removed component | Reason |
| --- | --- |
| `src/nouc_studio/studio/` (`generator.py` 1,437 LOC, `launcher.py`, `querychat_engine.py`, `workbench.py`) & `marimo-studio` dependency | Hard-pinned `marimo==0.25.2`, duplicated SQL execution, injected unescaped HTML (`AG304`), and imposed heavy JS view builds. Retired frankly in favor of native Marimo `0.26+` + `marimo-export 0.3+`. |
| `src/nouc_studio/memory/` (`store.py`, `models.py`, 574 LOC) & `nouc memory` CLI | Stale seed rules (`verified=True`) and P0 privacy leak copying global episodes into `adaptive_memory_snapshot.json`. Replaced by executable verification gates + untracked local `nouc friction` adaptation loop. |
| `src/nouc_studio/agents/` (`orchestrator.py`, `specialists.py`) | Misleading multi-agent framing for a sequential deterministic pipeline; swallowed LLM errors and silently fell back to synthetic data. Replaced by explicit `pipeline/planner.py` + `pipeline/runner.py`. |
| `src/nouc_studio/verification/deepeval_auditor.py` & `doc_verifier.py` | Misnamed heuristic module (never ran DeepEval) and prose MCP stub. Replaced by `verification/disclosure.py` and `verification/introspection.py`. |
| `src/nouc_studio/demos.py` & `nouc demos` CLI | Generated legacy Studio demo directories; synthetic sample fixtures remain under `examples/` for `examples/offline_walkthrough.py`. |
| 7 legacy Studio/memory skills + `docs/studio-launch*.md` | Assumed mandatory `marimo-studio` and `AdaptiveMemoryStore`. Replaced by 4 focused, Studio-free skills: `nouc-lineage-analysis`, `nouc-marimo-export`, `nouc-ux-design`, and `nouc-workflow-adaptation` (7 canonical bootstrap files, or 5 with `--agent agents`). |
| Core dependencies `marimo-studio`, `wigglystuff`, `pydantic-ai-slim`, `google-genai` | Removed `marimo-studio`/`wigglystuff` completely; moved `pydantic-ai-slim`/`google-genai` to optional `[llm]` extra; added optional `[browser]` extra (`playwright`). |

### Kept (and hardened)
| Kept component | How it evolved |
| --- | --- |
| `src/nouc_studio/graph/` (`engine.py`, `models.py`, `uncertainty.py`) | Kept `rustworkx.PyDiGraph` DAG & SHA-256 `SourceCoordinates`; replaced `confidence_interval_95` with honest `heuristic_range` + `uncertainty_method` with backward-compatible JSON migration; capped unvalidated `TrustGrade` at `C`; added `NOTEBOOK_CELL` and `EXPORT_ARTIFACT`. |
| `src/nouc_studio/ingestion/` (`tabular.py`, `documents.py`, `code_ast.py`, `pipeline.py`) | Kept Polars/fastexcel/pypdf/docx/pptx/Pillow/AST readers; fixed unvalidated source nodes to emit `validation_pass_rate=None`. |
| `src/nouc_studio/verification/pointblank_qa.py` & `monty_sandbox.py` | Connected to real Monty column summation/mean and independent Parquet + `--checks` numeric oracle assertions. |
| `src/nouc_studio/bootstrap.py`, `scripts/release.py`, `scripts/check_bootstrap_install.py` | Kept atomic, symlink/junction-safe consumer project bootstrapping and strict wheel/sdist checks (also blocking `.nouc-studio/friction/`); synced allowlist to 7 canonical files and added `--agent agents`. |
| `examples/offline_walkthrough.py` & `examples/ui_contract.py` | Upgraded walkthrough to Marimo 0.26+, `marimo-export 0.3.0`, and real `AcceptanceCheck` expectations; updated `ui_contract.py` for `heuristic_range`/`uncertainty_method`. |

---

## 5. Verification Matrix: Verified vs Deduced vs Not Tested

### Empirically Verified (2026-12-12)
- Solver conflict proof: `uv pip compile --python 3.13` fails for `marimo>=0.26.0` + `marimo-studio==0.4.2`.
- Locked `.venv` sync with `marimo==0.26.1` and `marimo-export==0.3.0` (`92` core packages; zero `marimo-studio`, `wigglystuff`, or `playwright` in core).
- Static, unit, and integration suites: `ruff check`, `ty check`, full `pytest` suite (including count invariance on `customers`/`orders`/`headcount`/`enrolled_patients`/`monthly_requests_k`, `active_dataset` filtering, tampered-trace Parquet oracle failure, `--checks` failure/pass, `--mak` fail-closed, single SQL source equality, `range(1e10)` DuckDB pushdown <1 ms, `confidence_interval_95` backward compatibility, HTML-escaped hostile title runtime check, `nouc friction` incident/secret/recurrence/budget invariants, relative markdown link verification, and wheel/sdist build + isolated `check_bootstrap_install.py`).
- External `mak verifier --conseils --json` on generated `app.py`: 0 errors, 0 warnings, 0 advices (18 cells passing `--sandbox=uv`).
- Versioned desktop browser tests (`tests/test_browser_check.py` / `nouc check-browser`, `--disable-gpu`): negative clipped-card failure at `1280×800` + positive zero-overflow pass at `1440×900` & `1280×800` on generated app & air-gapped `file://` offline HTML, enforced in CI (`browser-gate` job on `ubuntu-24.04` with `NOUC_REQUIRE_BROWSER_TESTS=1`).
- GitHub Actions CI matrix: **`ubuntu-24.04` and `windows-2025` on Python `3.12` and `3.13`** (including `nouc friction audit-instructions` and `nouc verify dist/public-example/app.py --ty`), plus **`browser-gate`** on `ubuntu-24.04` / Python `3.12` running Playwright Chromium browser tests and `nouc check-browser`.

### Deduced (not benchmarked here)
- Large-table scaling (`>100k` rows): Marimo 0.26.1 and Arrow IPC streaming are designed for large datasets, and `overview_panel` caps preview at `.head(100)`, while raw-value Monty summation caps at `10,000` rows before delegating to Polars.

### Explicitly Not Tested
- **macOS**: NOT in `.github/workflows/ci.yml` and NOT run locally.
- **GPU / PyTorch notebooks**: Not exercised on this machine.
- **Optional `[llm]` live provider calls**: Tested only offline mode and the missing-extra warning path.
- **`@marimo-team/marimo-export` JavaScript/npm viewer bundle**: Only Python `open_recording()`/`read_recording_state()` and our zero-CDN `file://` HTML viewer were tested.
- **Live `marimo pair` interactive agent session**.
