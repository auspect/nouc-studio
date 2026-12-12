# First-Principles Redesign: Marimo-First, Studio-Optional Architecture (2026-12-12)

This ADR documents the from-scratch redesign of `nouc-studio` prompted by
operational lessons from two sibling Marimo repositories—`amelioration-continue`
(9 GPU-backed notebooks, each with 3 `marimo-studio 0.4.2` views) and
`marimo-agent-kit` (`mak verifier` and agent-authoring rules)—combined with
empirical testing of **Marimo `0.26.1`** and **`marimo-export 0.3.0`**.

It is intentionally written to be challenged: every claim below separates what
was **empirically measured**, what is **deduced from upstream code or
architecture**, and what was **not tested**.

---

## 1. Diagnosis (*Le constat*)

### What `nouc-studio` actually did and for whom
Before this redesign, `nouc-studio` tried to be two incompatible things at once:
1. A Python analysis compiler turning local business files (CSV, Excel, Parquet,
   PDF, DOCX, PPTX, code) into auditable metrics with SHA-256 provenance,
   `rustworkx` lineage graphs, Pointblank QA, and Monty formula checks.
2. A heavy multi-agent + `marimo-studio` frontend generator wrapped in a
   dual-tier DuckDB/JSONL failure-memory database, 7 overlapping skills, and a
   1,437-line custom `marimo-studio` React/Svelte template compiler.

Its real audience is an analyst or coding agent producing **auditable,
reproducible, inspectable evidence apps** from local files—not maintaining a
bespoke React/Svelte bundler inside a Python package.

### Structural flaws exposed by `amelioration-continue`, `marimo-agent-kit`, and live testing

| Flaw in previous design | Evidence observed | Why patching was not enough |
| --- | --- | --- |
| **Hard Marimo version pin via `marimo-studio`** | `marimo-studio 0.4.2` (2026-11-30) hard-pins `marimo==0.25.2` and `marimo-export<0.3,>=0.2.2`. Verified with `uv pip compile --python 3.13`: `marimo>=0.26.0` + `marimo-studio==0.4.2` is **mathematically unsatisfiable**. | Any core dependency on `marimo-studio` blocks Marimo `0.26.1+` (Host Protocol v1, 5× faster startup, built-in `marimo pair`, lazy tables, persistent cache pruning) and `marimo-export 0.3+`. |
| **Frontend build tax & Windows path breakage** | `amelioration-continue` measured 66–90 s per Studio view build, Windows `MAX_PATH` failures unless `MARIMO_STUDIO_STATE_DIR` was shortened to `C:\mss`, Svelte `node_modules` resolution bugs, React projected-slot hydration pitfalls, and 21–22 MB / ~260-file zero-python Studio exports. Baseline warm walkthrough on 6 CSV rows took **56.41 s** (116.27 s cold). | The Studio build step sat directly in the critical path of every analysis run, even when native Marimo or a lightweight recording already served the user's need. |
| **Generated notebooks violated Marimo hygiene rules** | Running `mak verifier --conseils --json` on the pre-redesign generated `app.py` produced **13 constats**: 4 warnings (`AG304` unescaped `mo.Html` XSS/injection risk) and 9 conseils (6× `AG204` up to 43 `_private` variables per cell, 2× `AG207` cells up to 157 lines, 1× `AG109` broad `except Exception`). | The 1,437-line string template treated Marimo as a shell for raw HTML/JS injections instead of idiomatic `with app.setup:` + `@app.function` + native widgets. |
| **Prose failure memory failed both reliability and privacy** | `amelioration-continue` (`decisions/0008`) noted that storing prose lessons in DuckDB/JSONL did not stop tests from hitting Windows path bugs. Meanwhile `nouc-studio`'s `AdaptiveMemoryStore` seeded 13 stale rules (`verified=True` by default, citing old `marimo-studio`/`wigglystuff` APIs) and copied both **local and global** memory episodes into `adaptive_memory_snapshot.json` inside every build output. | A shadow prose memory database is a P0 privacy hazard and an unverified cache. Invariants belong in executable gates (`marimo check`, `marimo export session`, `mak verifier`, `ruff`, `ty`, `pytest`). |
| **Epistemic and security defects in core logic** | (a) Heuristic quadrature ranges were stored in `confidence_interval_95` and UI cards fell back to a fabricated `98%` score; (b) unvalidated raw source nodes defaulted to `validation_pass_rate=1.0`, letting unvalidated metrics earn `TrustGrade.A`; (c) the scenario slider scaled row counts under `%` shocks; (d) `nouc verify` ran a tautological `1 + 1 == 2` Monty check; (e) SQL keyword regex filtering left DuckDB external file readers (`read_csv`, `read_parquet`, `glob`) reachable. | These defects were baked into core data models, planner heuristics, and dual SQL engines (`querychat_engine.py` vs generated notebook). |
| **Dependency bloat & fake abstractions** | Core `.venv` installed **135 packages** including `marimo-studio`, `wigglystuff` (which `amelioration-continue` found deep-copies large state objects), `ipython`, `ipywidgets`, `loro`, `tree-sitter`, `pydantic-ai-slim`, and `google-genai`, even though the pipeline ran deterministically offline and only called an LLM for one optional sentence (swallowing failures). `deepeval_auditor.py` did not use DeepEval at all. | Core runtime needed to shrink to the exact deterministic evidence compiler, with optional extras (`[llm]`, `[verify]`, `[extraction]`) and an external Studio adapter. |

---

## 2. From-Scratch Architecture & Rejected Options

### Core principle: **Compute Once in Marimo 0.26+, Present Anywhere**

The redesigned system separates four responsibilities cleanly:

1. **Evidence Core (`graph/`, `ingestion/`, `query/`, `pipeline/`, `verification/`)**:
   - SHA-256 provenance ingestion (`EmptyIngestionError` on empty inputs unless
     `allow_demo_fallback=True`).
   - Honest uncertainty (`heuristic_range`, `uncertainty_method="quadrature_heuristic"|"unknown"`,
     `validation_pass_rate=None` on unvalidated nodes capping `TrustGrade` at `C`).
   - Explicit `scalable: bool` on planned metrics so counts/rates/latencies
     never scale under `%` sensitivity shocks.
   - Single hardened read-only DuckDB SQL executor (`enable_external_access=false`,
     `lock_configuration=true`, single-statement enforcement, blocking mutating/admin
     statements and file/network table functions).
   - Real metric assertions in `pydantic-monty` (non-negative counts, value within
     `heuristic_range`) plus deterministic `disclosure.py` auditing.

2. **Idiomatic Marimo 0.26+ Notebook Compiler (`notebook/generator.py`, `notebook/runner.py`)**:
   - Emits self-contained PEP 723 `app.py` targeting `marimo>=0.26.1` with zero
     CDNs, zero unescaped `mo.Html`, `with app.setup:`, pure `@app.function` helpers,
     and short `@app.cell` blocks.
   - Publishes an explicit typed variable contract consumed identically by every
     presentation path: `metrics_summary`, `metrics_table`, `active_dataset`,
     `selected_trace`, `qa_table`.
   - Native desktop 3-tab UI (`Overview & scenarios`, `Lineage & quality`,
     `SQL explorer`) where `nav_tabs` lives in an independent zero-input cell so
     edits inside a tab never reset the active tab back to Overview.
   - Served immediately with `nouc run app.py` or edited with `nouc edit app.py`
     (`--watch`, ready for Marimo 0.26's native `marimo pair`).

3. **Lightweight Verified Multi-State Export (`export/recorder.py`)**:
   - Uses **`marimo-export 0.3.0`** over Marimo 0.26+'s **Host Protocol v1**.
   - Notably, `marimo-export` bans importing `marimo` in its own source code—it
     launches Marimo as a subprocess over a versioned protocol and has **zero
     `marimo` version pin**.
   - Records `baseline` (`0%`), `downside` (`-10%`), and `upside` (`+10%`)
     snapshots into a SHA-256 content-addressed Recording v1 directory
     (`recording.json`, `states/<sha256>.json`, `media/<sha256>` for JSON and
     Apache Arrow IPC streams).
   - Readable in Python via `read_recording_state()` with zero Marimo dependency,
     verifiable cryptographically via `nouc verify-recording`, and optionally
     rendered into a **zero-CDN, `file://`-openable interactive HTML report**
     (`app_offline_report.html`).

4. **Strictly Optional Studio Adapter (`studio_adapter.py`)**:
   - Zero top-level `marimo_studio` import; zero `marimo-studio` dependency in
     `pyproject.toml`.
   - Detects at runtime via `importlib.util.find_spec("marimo_studio")` whether a
     future compatible `marimo-studio` is installed; otherwise prints clear
     guidance pointing to `nouc run`, `nouc export`, or an isolated legacy `uvx`
     invocation with a short `MARIMO_STUDIO_STATE_DIR` on Windows.

### Options Considered and Rejected

| Option | Verdict | Why rejected |
| --- | --- | --- |
| **A. Keep `marimo-studio` as a `[studio]` optional extra in `pyproject.toml`** | **Rejected** | `uv pip compile` proved `marimo-studio==0.4.2` (`marimo==0.25.2`, `marimo-export<0.3`) is solver-incompatible with `marimo>=0.26.1` and `marimo-export>=0.3.0`. Putting it in `[project.optional-dependencies]` would break `uv sync --all-extras` or force downgrading core Marimo. When upstream unpins `marimo-studio`, `studio_adapter.py` will work automatically without touching core. |
| **B. Keep `AdaptiveMemoryStore` but strip global leaks** | **Rejected** | Even project-local prose memory drifted stale (13 hardcoded seed rules) and failed to prevent regressions in `amelioration-continue`. Executable verification (`marimo check`, `marimo export session`, `mak verifier`, `pytest`, `ruff`, `ty`) plus versioned ADRs solve the actual problem with zero privacy surface. |
| **C. Replace Marimo UI with an OpenUI / custom React SPA** | **Rejected** | Recreates the exact frontend build/bundling/hydration maintenance burden we are removing. Native Marimo 0.26+ already delivers reactive controls, Mermaid diagrams, tables, and `marimo pair` with zero JS build step, while `marimo-export` provides a clean headless JSON+Arrow contract if a custom web frontend is ever needed later. |
| **D. Rely solely on `marimo export html` instead of `marimo-export`** | **Rejected as primary** | Native `marimo export html` (still available via `nouc export --format html`) captures only a single static state without typed JSON/Arrow programmatic access or SHA-256 manifest verification across scenarios. `marimo-export 0.3.0` captures multi-state typed evidence cleanly in ~19 s and ~200 KiB. |

---

## 3. Vertical Slice Proof & Empirical Measurements

All measurements below were run on **2026-12-12** on Windows 11 (Python 3.14.7,
CPU-only, GPU untouched, `uv` locked environment) against the synthetic 6-row
`examples/sample_bundle/quarterly_financials.csv` walkthrough.

| Metric | Before redesign (`main`) | After redesign (`auspect/refonte-marimo`) | Delta / Outcome |
| --- | ---: | ---: | --- |
| Core `marimo` / `marimo-export` | `0.25.2` / `0.2.2` | **`0.26.1` / `0.3.0`** | Unblocked latest Marimo + Host Protocol v1 |
| Installed `.venv` packages | `135` | **`92`** | **-43 packages (-31.9%)** |
| Warm walkthrough (build + `ty` gate, no export) | `56.41 s` (`116.27 s` cold) | **`15.85 s`** internal (`19.54 s` wall incl. `uv run`) | **3.5× faster** |
| Warm walkthrough + 3-state `marimo-export` + offline HTML + `ty` | N/A | **`34.42 s`** internal (`19.11 s` recording) | Full verified 3-state recording faster than old single-app build |
| Core output footprint (no recording) | `55 files / 580,011 B` | **`8 files / 396,573 B`** | -85% file count, zero Studio build cache |
| Multi-state recording footprint (`baseline`/`downside`/`upside`) | Studio zero-python export ~21–22 MB / ~260 files (`amelioration-continue`) | **`15 files / 203,994 B`** (~199 KiB; 24 files / 618 KiB total dir) | **~100× lighter** than Studio zero-python bundle |
| External `mak verifier --conseils --json` on generated `app.py` | **13 constats** (0 err, 4 `AG304` warn, 9 conseils: 6× `AG204`, 2× `AG207`, 1× `AG109`) | **0 constats** (`statut: propre`, 0 err, 0 warn, 0 conseils; 16 cells, 0 errors with `--sandbox=uv`) | Clean pass on all `marimo-agent-kit` rules |
| Scenario values (`baseline` / `downside -10%` / `upside +10%`) | Scaled row counts alongside revenue | Revenue: `691,900` / `622,710` / `761,090`; Row count: `6` / `6` / `6` | Additive-only scaling verified in Python & browser |
| Live desktop Chromium (`1440×900` & `1280×800`, `--disable-gpu`) | Overview only (partial) | **All 3 tabs verified**: 0 console/page errors, 0 horizontal overflow (`scrollWidth == innerWidth`), slider `+10%` → `761,090` (`6 rows` fixed), Mermaid + SHA-256 proof visible, `SELECT * FROM read_csv(...)` blocked in UI, active tab stays on SQL explorer after edit | Caught and fixed a real tab-reset bug during testing (`nav_tabs` isolated in its own cell) |
| Zero-CDN `file://` offline HTML (`app_offline_report.html`) in Chromium | Did not exist | **0 external network requests** (all non-`file://` aborted), 0 console/page errors, 0 overflow, `<select>` switches `baseline`/`upside`/`downside` accurately | Fully air-gapped deliverable verified |
| Windows `MAX_PATH` empirical probe (without `LongPathsEnabled`) | Studio failed above ~110 chars | `marimo-export 0.3.0` passed at **156 chars**, failed at **245 chars** (staging overhead ~86 chars → safe ceiling ~170 chars) | Documented empirically in `skills/nouc-marimo-export/SKILL.md` |

### Notable bug caught only by real desktop browser verification
During the first Playwright run, clicking **Lineage & quality** or editing a
query in **SQL explorer** exposed that wrapping reactive panels inside a single
`mo.ui.tabs({"Overview": overview_panel, ...})` cell caused Marimo to recreate
the tab widget and snap back to tab 0 whenever any inner widget re-evaluated.
Splitting `workspace_nav` (zero-dependency `mo.ui.tabs` cell) from
`workspace_view` (downstream panel router) resolved the bug completely and was
re-verified in Chromium. Neither `marimo check`, `marimo export session`,
`mak verifier`, nor `pytest` detected this before browser execution.

---

## 4. What Was Removed vs Kept

### Removed (and why)
| Removed component | Reason |
| --- | --- |
| `src/nouc_studio/studio/` (`generator.py` 1,437 LOC, `launcher.py`, `querychat_engine.py`, `workbench.py`) | Hard-coupled core to `marimo-studio` (`marimo==0.25.2`), duplicated SQL execution, injected unescaped HTML (`AG304`), and imposed 66–90 s JS view builds. Replaced by `notebook/`, `query/executor.py`, `export/recorder.py`, and optional `studio_adapter.py`. |
| `src/nouc_studio/memory/` (`store.py`, `models.py`, 574 LOC) & `nouc memory` CLI | Stale seed rules (`verified=True`), ineffective prose guardrails, and P0 privacy leak via `adaptive_memory_snapshot.json` copying global episodes into deliverables. Replaced by executable verification gates. |
| `src/nouc_studio/agents/` (`orchestrator.py`, `specialists.py`) | Misleading multi-agent framing for a sequential deterministic pipeline; swallowed LLM errors and silently fell back to synthetic data. Replaced by explicit `pipeline/planner.py` + `pipeline/runner.py`. |
| `src/nouc_studio/verification/deepeval_auditor.py` & `doc_verifier.py` | Misnamed heuristic module (never ran DeepEval) and DeepWiki MCP prose stub. Replaced by `verification/disclosure.py` and `verification/introspection.py`. |
| `src/nouc_studio/demos.py` & `nouc demos` CLI | Generated legacy Studio demo directories; synthetic sample fixtures remain under `examples/` for `examples/offline_walkthrough.py`. |
| 7 legacy skills (`adaptive-failure-memory`, `deepwiki-live-grounding`, `epistemic-lineage-studio`, `marimo-pair-sandbox`, `studio-experience-design`, `studio-launch-recovery`, `studio-view-authoring`) + `docs/studio-launch*.md` | Overlapped, assumed mandatory `marimo-studio` + `AdaptiveMemoryStore`, and ballooned `nouc init` to 11 files. Consolidated into 3 sharp skills (`nouc-lineage-analysis`, `nouc-marimo-export`, `nouc-optional-studio`) and 6 canonical bootstrap files (4 with `--agent agents`). |
| Core dependencies `marimo-studio`, `wigglystuff`, `pydantic-ai-slim`, `google-genai` | Removed `marimo-studio`/`wigglystuff` completely from core; moved `pydantic-ai-slim`/`google-genai` to optional `[llm]` extra. |

### Kept (and hardened)
| Kept component | How it evolved |
| --- | --- |
| `src/nouc_studio/graph/` (`engine.py`, `models.py`, `uncertainty.py`) | Kept `rustworkx.PyDiGraph` DAG & SHA-256 `SourceCoordinates`; replaced `confidence_interval_95` with honest `heuristic_range` + `uncertainty_method`; capped unvalidated `TrustGrade` at `C`; added `NOTEBOOK_CELL` and `EXPORT_ARTIFACT` node kinds. |
| `src/nouc_studio/ingestion/` (`tabular.py`, `documents.py`, `code_ast.py`, `pipeline.py`) | Kept Polars/fastexcel/pypdf/docx/pptx/Pillow/AST readers; fixed unvalidated source nodes to emit `validation_pass_rate=None`. |
| `src/nouc_studio/verification/pointblank_qa.py` & `monty_sandbox.py` | Kept unchanged in core role; connected `AnalysisPipeline` to real metric invariant assertions in Monty instead of `1 + 1 == 2`. |
| `src/nouc_studio/bootstrap.py`, `scripts/release.py`, `scripts/check_bootstrap_install.py` | Kept atomic, symlink/junction-safe consumer project bootstrapping and strict wheel/sdist release inspection; updated allowlists to the 6 canonical files and added `--agent agents` alongside `--agent copilot`. |
| `examples/offline_walkthrough.py` & `examples/ui_contract.py` | Upgraded walkthrough to run on Marimo 0.26+ with `marimo-export 0.3.0` verification and offline HTML; updated `ui_contract.py` to surface `heuristic_range` and `uncertainty_method`. |

---

## 5. Verification Matrix: Verified vs Deduced vs Not Tested

### Empirically Verified (executed on this PC, 2026-12-12)
- Solver conflict proof: `uv pip compile --python 3.13` fails for `marimo>=0.26.0` + `marimo-studio==0.4.2`.
- Locked `.venv` sync with `marimo==0.26.1` and `marimo-export==0.3.0` (`92` packages vs `135` previously; zero `marimo-studio` or `wigglystuff`).
- Static & test gates: `ruff check`, `ty check`, and full `pytest` suite (`168` tests) including relocation after deleting original inputs, `EmptyIngestionError`, `allow_demo_fallback=True`, SQL hardening (`read_csv`/`read_parquet`/`DROP`/multi-statement/engine-level `enable_external_access=false`), and wheel/sdist build + isolated `check_bootstrap_install.py`.
- End-to-end walkthrough timings and footprint (`15.85 s` without export; `34.42 s` with 3-state `marimo-export` recording + offline HTML + `ty`; `15` files / `203,994 B` recording).
- External `mak verifier --conseils --json` on generated `app.py`: `statut: propre` (`0` errors, `0` warnings, `0` conseils, `16` cells passing `--sandbox=uv`).
- Real Chromium desktop verification (`1440×900` & `1280×800`, `--disable-gpu`) of both live `nouc run app.py` and `file://` `app_offline_report.html` with external network blocked.
- Windows `MAX_PATH` probe for `marimo-export 0.3.0` (pass at 156 chars, fail at 245 chars).

### Deduced (grounded in inspected upstream code/docs, not re-executed end-to-end here)
- Future `marimo-studio >= 0.5` compatibility: `studio_adapter.py` assumes `marimo_studio.authoring.open_workspace(...)` retains its `.status()`, `.view(name).build(profile=...)`, and `.validate(level=...)` API if/when upstream unpins `marimo`. If upstream changes that API, `studio_adapter.py` will need an update, while core remains unaffected.
- Performance on large tables (`>100k` rows): Marimo 0.26.1 release notes and `marimo-export 0.3.0` Apache Arrow streaming support indicate much better scaling than JSON serialization, and `overview_panel` caps preview at `.head(100)`, but large-dataset latency was not benchmarked here.

### Explicitly Not Tested
- **Linux and macOS execution**: All runs were on Windows 11 / Python 3.14.7; Linux (`ubuntu-24.04`) and macOS CI checks will run on the GitHub PR workflow.
- **GPU notebooks or `torch`/ML workloads**: Explicitly untouched because the machine's GPU was in active use by the owner; lessons from `amelioration-continue` (e.g., avoiding `wigglystuff` `StateViewer` deep copies and `persistent_cache` gotchas) are carried as architectural principles and skills, not re-benchmarked on GPU here.
- **Optional `[llm]` extra live provider calls**: Tested only the offline default path and the missing-extra warning path; no external LLM API calls or credentials were used.
- **`@marimo-team/marimo-export` JavaScript/npm viewer bundle**: Only Python `open_recording()`/`read_recording_state()` and our zero-CDN `file://` HTML viewer were tested against the Recording v1 directory; the upstream JS npm reader was not bundled or executed in Node/browser.
- **Interactive `marimo pair` live agent pairing session**: Confirmed `marimo 0.26.1` exposes `marimo pair` and `nouc edit` passes `--watch --no-sandbox`, but did not drive a live `marimo pair` session end-to-end.
- **Legacy `marimo-studio 0.4.2` isolated `uvx` fallback**: Not executed against a generated notebook because `marimo-studio 0.4.2` requires `marimo==0.25.2` and hand-authored Studio view files that this redesign deliberately stopped generating by default.
