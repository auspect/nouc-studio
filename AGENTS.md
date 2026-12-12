# AGENTS.md — Coding Agent Instructions for Nouc Studio

`nouc-studio` is an auditable analysis and evidence compiler built on modern
**Marimo (`>=0.26.1`)** and **`marimo-export` (`>=0.3.0`)**. `marimo-studio` is
strictly optional and never pins or blocks the Marimo backend.

## 0. Clarify the User's Need Before Implementation

For any new analysis, dashboard, or business workflow:

1. Read only the designated business inputs with read-only tools. Never read
   historical tester briefs, fixture oracles, expected-result tables, or
   completed demos to infer the user's missing answers.
2. Ask **1–3 contextual questions**, each with **2–4 concrete choices** and a
   writable custom alternative (use the host's native questions tool when
   available; otherwise numbered choices in chat plus *"Other — describe your
   preference"*). Never exceed three questions in a batch or append free-text
   catch-all questions. Prioritize consequential business rules (scope, cutoff
   dates, units, exclusions, formulas) before cosmetic preferences.
3. Wait for the user's answers before writing implementation files or running a
   build (silence or a recommended default is not an answer). Honor an explicit
   instruction to skip questions by recording assumptions explicitly.
4. Summarize the agreed objective, inputs, units/snapshot, business rules,
   assumptions, and acceptance checks in chat and save that brief alongside the
   app before coding. Reuse answers on follow-up turns.

## 1. Specialized Skills (`skills/`)

Load the relevant skill before implementing or verifying:

- [`skills/nouc-lineage-analysis/SKILL.md`](skills/nouc-lineage-analysis/SKILL.md):
  SHA-256 ingestion provenance, `LineageGraphEngine` (`rustworkx`), Posit
  `pointblank` QA, `pydantic-monty` invariants, hardened read-only DuckDB SQL,
  and honest uncertainty reporting.
- [`skills/nouc-marimo-export/SKILL.md`](skills/nouc-marimo-export/SKILL.md):
  Marimo 0.26+ notebook authoring (`with app.setup:`, pure `@app.function`,
  `marimo pair`), `marimo-agent-kit` (`mak verifier`), and `marimo-export 0.3+`
  verified multi-state recordings.
- [`skills/nouc-optional-studio/SKILL.md`](skills/nouc-optional-studio/SKILL.md):
  When and how to opt into `marimo-studio` without pinning core Marimo.

## 2. Core Engineering Rules

1. **Zero `pip`**: always use `uv` (`uv sync`, `uv add`, `uv run`) or `pixi`.
   Standalone notebooks declare dependencies in a PEP 723 `# /// script` header
   targeting `marimo>=0.26.1`.
2. **Zero Blind Trust**: inspect live installed symbols before generating code
   (`uv run nouc ground --module <mod> --symbol <sym>` or `mak api` for Marimo).
3. **Compute Once, Present Everywhere**: keep data loading, QA, formulas, and
   scenario logic in pure Python functions and export typed variables
   (`metrics_summary`, `metrics_table`, `active_dataset`, `selected_trace`,
   `qa_table`). Native `marimo run`, `marimo-export`, and any optional view
   consume the same authoritative values.
4. **Honest Evidence & Privacy**: never label heuristic sensitivity bounds as
   statistical 95% confidence intervals, never invent confidence scores for
   unvalidated metrics, never scale counts under percentage shocks, and never
   copy local agent state or secrets into generated artifacts.
5. **Executable Verification Over Prose Rules**: verify every deliverable with
   real commands and browser checks where available:

```bash
uv run nouc build --need "<objective>" --input <path> --output dist/analysis_app --export
uv run nouc verify dist/analysis_app/app.py --ty --recording dist/analysis_app/recording
uv run nouc run dist/analysis_app/app.py
uv run ruff check src tests
uv run ty check src tests
uv run pytest -v
```

For UI deliverables, exercise the running Marimo app in a real desktop browser
(1440×900 and 1280×800), change real controls, and verify zero console errors
and zero horizontal overflow. If browser tools are unavailable, state that the
browser gate is unverified.
