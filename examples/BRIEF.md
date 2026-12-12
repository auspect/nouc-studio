# Public documentation examples

## Objective and scope

Help a contributor run the redesigned Marimo 0.26+ analysis pipeline, inspect its
cryptographically verified `marimo-export 0.3+` recordings and lineage evidence,
and evaluate a constrained UI contract. This is developer documentation, not a
domain business application or an OpenUI integration. Repository prose is English.

Review date: **2026-12-12**. Use the repository's locked environment (`marimo>=0.26.1`,
`marimo-export>=0.3.0`, zero `marimo-studio` requirement). Only the six synthetic
rows in `sample_bundle/quarterly_financials.csv` are inputs to the walkthrough.
Do not inspect or reuse user input folders, prior tester answers, private reports,
or credentials as example material.

## Data and rules

- The six rows form the whole teaching dataset. No reporting date is encoded;
  the filename does not establish a quarter or a current market observation.
- Revenue and operating cost use synthetic USD amounts. `latency_ms` contains
  example measurements; its mean is descriptive, not a pooled percentile.
- Expected baseline coverage is six rows; revenue totals 691,900 and operating
  cost totals 252,100. No currency conversion, valuation, or forecasting applies.
- Scenario shocks (`-10%` downside, `0%` baseline, `+10%` upside) scale only
  metrics explicitly marked `scalable=True`; row counts and descriptive means
  stay fixed across scenarios.
- Use the generic offline planner (`NOUC_DEFAULT_LLM_MODEL=offline`), disable
  `.env` loading, refuse an existing output directory, and emit zero failure
  memory files. Generated artifacts remain local under ignored `dist/`.

## Acceptance

The walkthrough must:
1. Build a self-contained Marimo 0.26+ `app.py`, evidence JSONs, and a
   `recording.plan.yaml` with zero `marimo-studio` dependency.
2. Pass the deterministic verification gate (`marimo check --strict`, isolated
   `marimo export session`, `ruff`, `ty`, real Monty metric assertions,
   Pointblank QA, and explanation disclosure checks) and `0/0/0` under external
   `mak verifier --conseils`.
3. Capture and SHA-256 verify a 3-state `marimo-export 0.3+` recording
   (`baseline`, `downside`, `upside`) plus a zero-CDN `file://` offline HTML
   report, confirming additive revenue scales (`622,710` / `691,900` / `761,090`)
   while row count stays `6`.
4. Pass desktop browser acceptance at `1440×900` and `1280×800` on both the
   live `nouc run` Marimo app (slider update, Lineage & quality tab, SQL explorer
   valid & blocked queries) and the `file://` offline HTML viewer with external
   network requests blocked.

The UI contract example (`examples/ui_contract.py`) must reject unknown
components, unknown/duplicate metric IDs, and caller-supplied evidence, resolving
`heuristic_range`, `uncertainty_method`, grades, and caveats strictly from the
backend trace.
