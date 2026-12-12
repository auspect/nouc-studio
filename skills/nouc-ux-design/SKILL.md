---
name: nouc-ux-design
description: >-
  Design and review desktop-first Nouc analysis applications, tables, controls,
  and progressive disclosure before coding and in a real browser.
---

# Desktop UX & Screen Design (Marimo-First)

Make the user's recurring analytical task efficient on a desktop screen. Desktop
is the default design target for Nouc applications; do not let mobile layouts
dictate desktop density, navigation, or interaction. This skill applies to
native Marimo 0.26+ apps and offline HTML exports.

## UI/UX review role

Before UI implementation, assign a UI/UX specialist subagent when the host
exposes delegation; otherwise perform an explicit desktop UX self-review. Give
it the agreed task, input schema, and target desktop viewports (`1440×900` and
`1280×800`). Keep business formulas and policy decisions with the implementing
agent and user.

## Before code: a compact desktop screen plan

Record a short screen plan inside the existing working brief (do not add a
cosmetic questionnaire):

- **Primary task and shortest path**: put the core analytical figures and
  working table on the first screen; move secondary tasks (deep lineage graphs,
  raw QA logs, SQL exploration) behind peer tabs or disclosure panels.
- **Hero hierarchy**: lead with business metrics (totals, margins, KPIs), never
  with dataset row-count metadata (`"6 rows"`) or fake units (`"total"`, `"avg"`).
  Keep row coverage as concise context next to the headline or inside the
  registry table.
- **Viewports and wrapping**: design for `1440×900` and `1280×800` at normal
  zoom. Limit top metric cards to at most 3 concise cards in a wrapping flex or
  responsive grid container so no card ever clips past `1280px`.
- **Observable acceptance**: define concrete flows (e.g., move scenario slider,
  switch tabs, run valid and rejected SQL, return without losing active tab or
  filter context).

## Layout, tables, and controls

- Keep closely related controls (`shock_pct`, trust filter, dataset choice)
  above the content they affect; isolate top-level navigation (`mo.ui.tabs`) in
  its own zero-dependency cell so reactive child updates never snap back to
  tab 0.
- Show material warnings, trust grade, and heuristic uncertainty next to the
  figure they qualify. Put full provenance trees, SQL, and QA checks behind
  discoverable tabs or `<details>` panels.
- Keep tables compact, readable, and aligned with real units (or empty unit
  when unspecified). Horizontal scroll is acceptable only inside a bounded
  scroll container whose own box fits cleanly inside the viewport.
- Choose controls by task: dropdowns for discrete lists, toggles for binaries,
  tabs for peer modes, sliders only for continuous sensitivity exploration
  (never for exact entry, never scaling discrete counts).

## After code: element-level desktop browser acceptance gate

Static checks (`marimo check`, `mak verifier`, `app.run()`, and page-level
`documentElement.scrollWidth == window.innerWidth`) do **not** catch clipped
cards inside `overflow: hidden` flex containers or broken tab persistence.

Always run the versioned browser gate (`uv run --with playwright nouc check-browser`):

```bash
uv run --with playwright nouc check-browser dist/analysis_app/app.py \
  --offline-html dist/analysis_app/app_offline_report.html \
  --expect-baseline "691,900" --expect-shocked "761,090" --expect-invariant "6 rows"
```

Verify across `1440×900` and `1280×800`:
1. Zero console errors and zero page errors.
2. Zero element-level horizontal overflow/clipping across light DOM and open
   Shadow DOM roots.
3. Real interactive state changes (slider step-by-step, tab switch, SQL block
   and tab retention after edit) and zero external network requests on `file://`
   offline HTML exports.
4. If Playwright or a browser binary is unavailable, state explicitly that the
   browser gate is **unverified**.
