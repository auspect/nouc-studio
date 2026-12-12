# AGENTS.md — Coding Agent Instructions for Nouc Studio

`nouc-studio` is an auditable analysis and evidence compiler built on modern
**Marimo (`>=0.26.1`)** and **`marimo-export` (`>=0.3.0`)**. `marimo-studio` is
retired from this repository so core Marimo upgrades are never pinned or blocked.

## 0. Clarify the User's Need Before Implementation

1. Read only designated business inputs (read-only). Never inspect prior tester
   briefs, fixture oracles, or completed demos to guess missing user answers.
2. Ask **1–3 choice questions** (2–4 concrete options plus a writable custom
   alternative; use the host's native questions tool when available). Never add
   a free-text catch-all question. Prioritize business rules (scope, cutoffs,
   units, exclusions, formulas) before layout details.
3. Wait for the user's answers before writing code or building. Honor an
   explicit instruction to skip questions by recording assumptions plainly.
4. Save a concise working brief (objective, inputs, units, rules, assumptions,
   screen plan, and acceptance checks) alongside the app before coding.

## 1. Specialized Skills (`skills/`)

- [`skills/nouc-lineage-analysis/SKILL.md`](skills/nouc-lineage-analysis/SKILL.md):
  SHA-256 provenance, `rustworkx` lineage, Pointblank QA, Monty invariants,
  hardened read-only DuckDB SQL, and honest uncertainty.
- [`skills/nouc-marimo-export/SKILL.md`](skills/nouc-marimo-export/SKILL.md):
  Marimo 0.26+ authoring (`with app.setup:`, `@app.function`, `marimo pair`),
  optional `mak verifier`, and `marimo-export 0.3+` verified recordings.
- [`skills/nouc-ux-design/SKILL.md`](skills/nouc-ux-design/SKILL.md):
  Desktop screen plan, hero KPI hierarchy, compact tables, control choice, and
  element-level browser acceptance checks.
- [`skills/nouc-workflow-adaptation/SKILL.md`](skills/nouc-workflow-adaptation/SKILL.md):
  Local friction journal (`nouc friction`), incident vs irritant triage,
  promotion to executable checks on recurrence, and instruction line budgets.

## 2. Core Engineering Rules

1. **Zero `pip`**: use `uv` or `pixi`. Standalone notebooks use PEP 723
   `# /// script` headers targeting `marimo>=0.26.1`.
2. **Zero Blind Trust**: inspect live symbols with `uv run nouc ground --module <mod> --symbol <sym>`.
3. **Compute Once, Present Everywhere**: keep data loading, QA, formulas, and
   scenarios in pure Python functions exporting typed variables (`metrics_summary`,
   `metrics_table`, `active_dataset`, `selected_trace`, `qa_table`).
4. **Honest Evidence & Privacy**: never label heuristic ranges as 95% confidence
   intervals, never invent confidence scores, never scale counts under percentage
   shocks, and never commit or export `.nouc-studio/friction/` or secrets.
5. **Executable Verification Over Prose**:

```bash
uv run nouc build --need "<objective>" --input <path> --output dist/analysis_app --export --checks acceptance.json
uv run nouc verify dist/analysis_app/app.py --ty --recording dist/analysis_app/recording --checks acceptance.json
uv run --with playwright nouc check-browser dist/analysis_app/app.py --offline-html dist/analysis_app/app_offline_report.html
uv run ruff check src tests
uv run ty check src tests
uv run pytest -v
```

Exercise UI deliverables with `nouc check-browser` at 1440×900 and 1280×800
(zero console/page errors, zero element-level clipping across light and Shadow
DOM). If browser tools are unavailable, state that the browser gate is unverified.
