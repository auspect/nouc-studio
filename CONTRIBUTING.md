# Contributing to Nouc Studio

Use the [public examples](examples/README.md) to reproduce the pipeline and the
[architecture guide](docs/architecture.md) and [December 2026 redesign ADR](docs/redesign-2026-12.md)
to understand the Marimo-first design and its boundaries.
Review [public data and artifacts](docs/public-data.md) before staging changes.

Versions come from Git commits and release tags, never from a manually edited
package constant. See [Git versioning and tag-triggered publication](docs/publishing.md)
for development builds, the PyPI Trusted Publisher setup, and release checks.

## 1. Zero `pip` Policy
- **Never** use `pip install` in scripts, documentation, or agent prompts.
- Exclusively use **`uv`** (`uv sync`, `uv add`, `uv run`) or **`pixi`** (`pixi run`).
- Standalone Marimo notebooks must declare dependencies using **PEP 723** inline `# /// script` headers.

## 2. Zero Blind Trust in Parametric Knowledge
- Before integrating or modifying calls to rapidly evolving libraries (`marimo`, `marimo-export`, `polars`, `duckdb`, `pointblank`, `pydantic-monty`), verify symbols empirically in the installed environment:
  ```bash
  uv run nouc ground --module <module_name> --symbol <SymbolName>
  ```
- Never pin `marimo` to an older version in core dependencies and do not reintroduce `marimo-studio` (retired due to incompatible Marimo version pinning).

## 3. Graph-First Lineage & Epistemic Humility
- All data sources, transformations, validations, notebook exports, and KPIs must be registered as typed nodes and edges in `LineageGraphEngine` (`rustworkx.PyDiGraph`).
- Every output metric must carry an `UncertaintyProfile`, a `TrustGrade`, and explicit assumptions/caveats.
- Label heuristic sensitivity ranges (`heuristic_range`, `uncertainty_method="quadrature_heuristic"`) honestly; reserve statistical confidence intervals for a justified statistical model. Represent missing validation or unsupported uncertainty as `None` / `"unknown"` rather than zero or unverified `A`.

## 4. Workflow Friction & Adaptation Loop
- Log avoidable rework or review findings locally with `uv run nouc friction log` (stored in gitignored `.nouc-studio/friction/journal.jsonl`, never committed or packaged).
- Never modify agent instructions or skills for external environment incidents.
- Promote recurring irritants into executable checks (`pytest`, `nouc verify`, `nouc check-browser`) rather than piling prose onto `AGENTS.md`. Keep `AGENTS.md` within its 80-line budget (`uv run nouc friction audit-instructions`).

## 5. Pre-Commit Verification Gate
Before opening a Pull Request, ensure all checks pass with zero warnings/errors:
```bash
uv run ruff check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run ty check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run pytest -v
uv run nouc friction audit-instructions
```

Run changed examples using their documented commands. For notebook UI changes, run `uv run --with playwright nouc check-browser <app.py>` at 1440×900 and 1280×800.
