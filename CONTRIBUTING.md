# Contributing to Nouc Studio

Use the [public examples](examples/README.md) to reproduce the pipeline and the
[architecture guide](docs/architecture.md) and [December 2026 redesign ADR](docs/redesign-2026-12.md)
to understand the Marimo-first design and its boundaries.
Review [public data and artifacts](docs/public-data.md) before staging changes.

Versions come from Git commits and release tags, never from a manually edited
package constant. See [Git versioning and tag-triggered publication](docs/publishing.md)
for development builds, the PyPI Trusted Publisher setup and release checks.

## 1. Zero `pip` Policy
- **Never** use `pip install` in scripts, documentation, or agent prompts.
- Exclusively use **`uv`** (`uv sync`, `uv add`, `uv run`) or **`pixi`** (`pixi run`).
- Standalone Marimo notebooks must declare dependencies using **PEP 723** inline `# /// script` headers.

## 2. Zero Blind Trust in Parametric Knowledge
- Before integrating or modifying calls to rapidly evolving libraries (`marimo`, `marimo-export`, `polars`, `duckdb`, `pointblank`, `pydantic-monty`), verify symbols empirically in the installed environment:
  ```bash
  uv run nouc ground --module <module_name> --symbol <SymbolName>
  ```
- Never pin `marimo` to an older version in core dependencies, and never add a top-level import of `marimo_studio` in core modules. `marimo-studio` stays strictly optional and decoupled.

## 3. Graph-First Lineage & Epistemic Humility
- All data sources, transformations, validations, notebook exports, and KPIs must be registered as typed nodes and edges in `LineageGraphEngine` (`rustworkx.PyDiGraph`).
- Every output metric must carry an `UncertaintyProfile`, a `TrustGrade`, and explicit assumptions/caveats.
- Label heuristic sensitivity ranges (`heuristic_range`, `uncertainty_method="quadrature_heuristic"`) honestly; reserve statistical confidence intervals for a justified statistical model. Represent missing validation or unsupported uncertainty as `None` / `"unknown"` rather than zero or unverified `A`.

## 4. Executable Checks Over Prose Failure Memory
- Nouc Studio retired the local/global JSONL/DuckDB failure-memory store because prose rules did not enforce runtime invariants and leaked private episodes into deliverables.
- Record verified invariants as executable checks (`tests/`, `marimo check --strict`, `marimo export session`, `mak verifier --conseils`, `ruff`, `ty`) and concise dated ADR notes under `docs/`.

## 5. Pre-Commit Verification Gate
Before opening a Pull Request, ensure all checks pass with zero warnings/errors:
```bash
uv run ruff check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run ty check src tests scripts examples/offline_walkthrough.py examples/ui_contract.py
uv run pytest -v
```

Run changed examples using their documented commands. For notebook UI changes, exercise the running Marimo app (`nouc run <app.py>`) and offline HTML exports in a real desktop browser at 1440×900 and 1280×800.
