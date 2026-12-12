---
name: nouc-marimo-export
description: >-
  Author clean Marimo 0.26+ notebooks with an explicit data export contract,
  pair with `marimo pair` and `marimo-agent-kit` (`mak verifier`), and export
  SHA-256 verified multi-state recordings with `marimo-export` 0.3+.
---

# Marimo 0.26+ Authoring & `marimo-export` Recordings

## 1. Marimo 0.26+ Notebook Contract

Write notebooks that pass both `marimo check --strict` and `mak verifier --conseils`:

- Declare PEP 723 dependencies targeting `marimo>=0.26.1` (no `marimo-studio`,
  no external CDN scripts).
- Put imports exclusively in `with app.setup:` (never scatter imports across
  cells or place mutable values in setup).
- Put pure computation, formatting, and SQL helpers in `@app.function` so every
  `@app.cell` stays short (`<= 60` lines) with at most 4 `_private` names.
- Never read `widget.value` in the cell that creates the widget.
- Prefer native Marimo primitives (`mo.stat`, `mo.ui.table`, `mo.ui.tabs`,
  `mo.callout`, `mo.mermaid`, `mo.md(f"...")`) over interpolated `mo.Html(...)`.
- Resolve sibling data via `mo.notebook_dir()`, never hardcoded absolute paths.
- Export clean typed variables (`metrics_summary`, `metrics_table`,
  `active_dataset`, `selected_trace`, `qa_table`) so both the live app and
  `marimo-export` read the same values.

For generic Marimo rules and API lookup, complement this skill with
`marimo-agent-kit` (`mak verifier`, `mak api`) and `marimo pair` (built into
Marimo 0.26+).

## 2. Live Execution & Pairing

```bash
uv run nouc run dist/analysis_app/app.py
uv run nouc edit dist/analysis_app/app.py
```

`nouc edit` starts `marimo edit --no-sandbox --watch`, compatible with
`marimo pair` in Marimo 0.26.1.

## 3. Lightweight Verified Recordings (`marimo-export` 0.3+)

Use `marimo-export` whenever you want static, SHA-256 verified multi-state
outputs (JSON + Apache Arrow streams + HTML) without a Python server, without
Deno, and without pinning Marimo:

```bash
uv run nouc export dist/analysis_app/app.py --output dist/analysis_app/recording --replace --offline-html
uv run nouc verify-recording dist/analysis_app/recording
```

Consumers read recordings in Python (`marimo_export.open_recording`) with zero
`marimo` dependency, or in browser TypeScript (`@marimo-team/marimo-export`).
Keep recording output paths concise on Windows (~170 chars max without
`LongPathsEnabled`).
