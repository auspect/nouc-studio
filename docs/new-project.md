# Start a new project with uv and coding agents

Use a published wheel with Python 3.12+ and [uv](https://docs.astral.sh/uv/).
No clone of the Nouc development repository or model API key is required: the
core pipeline runs offline and deterministically on **Marimo 0.26+** and
**`marimo-export` 0.3+**, without requiring `marimo-studio`.

## Initialize a project (PowerShell)

Start in the parent directory of the new project and choose an unused directory name:

```powershell
uv init --bare --python 3.13 my-analysis
Set-Location my-analysis
uv python pin 3.13
uv add "nouc-studio[verify]"
uv run nouc init --agent copilot
```

Use `--agent agents` instead of `--agent copilot` when using an `AGENTS.md`-native
agent (Antigravity, Claude Code, Codex, OpenCode, or `marimo pair`) and you do
not need `.github/copilot-instructions.md` or `.github/agents/nouc-studio.agent.md`.

For a prerelease on TestPyPI, add an explicit TestPyPI index in `pyproject.toml`:

```toml
[tool.uv.sources]
nouc-studio = { index = "testpypi" }

[[tool.uv.index]]
name = "testpypi"
url = "https://test.pypi.org/simple/"
explicit = true
```

The `verify` extra supplies `ruff`, `ty`, and `pytest`. Add `nouc-studio[llm]`
only if you explicitly opt into cloud or self-hosted LLM assumption enrichment.

## One-shot initialization with uvx

An isolated CLI invocation can initialize an existing project directory without
first adding Nouc as a project dependency:

```powershell
uvx --python 3.13 --from "nouc-studio" nouc init --agent agents
```

An application that runs `nouc build`, `nouc run`, or `nouc export` still needs
project dependencies (`uv add "nouc-studio[verify]"`).

## Build, run, pair, and export

```powershell
# 1. Build a self-contained Marimo 0.26+ notebook + evidence bundle
uv run nouc build --need "Audit quarterly revenue and costs" --input data/revenue.csv --output dist/rev_app --export --offline-html

# 2. Serve natively on Marimo 0.26+ (zero Studio build step)
uv run nouc run dist/rev_app/app.py

# 3. Edit live with --watch (works directly with `marimo pair`)
uv run nouc edit dist/rev_app/app.py

# 4. Re-capture or verify lightweight multi-state recordings (marimo-export 0.3+)
uv run nouc export dist/rev_app/app.py --output dist/rev_app/recording --replace --offline-html
uv run nouc verify dist/rev_app/app.py --ty --recording dist/rev_app/recording
```

Need custom React/Svelte frontend projections? `marimo-studio` is strictly
optional and never installed in the core environment (as of `marimo-studio 0.4.2`,
it pins `marimo==0.25.2`, conflicting with `marimo>=0.26.1`). See
[`skills/nouc-optional-studio/SKILL.md`](../skills/nouc-optional-studio/SKILL.md)
and [`docs/redesign-2026-12.md`](redesign-2026-12.md) for isolated use.

## Repeat, upgrade, or inspect initialization

```powershell
uv run nouc init --agent copilot --dry-run
uv run nouc init --agent copilot
uv run nouc models
```

`init --agent copilot` writes six managed resources: `AGENTS.md`,
`.github/copilot-instructions.md`, `.github/agents/nouc-studio.agent.md`, and
three `skills/*/SKILL.md` files (`nouc-lineage-analysis`, `nouc-marimo-export`,
`nouc-optional-studio`). `init --agent agents` writes four managed resources
(`AGENTS.md` plus the three skills).

Its versioned manifest is `.nouc-studio/bootstrap.json`. Keep these files in
your application's Git history. An identical rerun does not rewrite them. On an
upgrade, unchanged managed files can be updated; user edits or unrelated existing
files cause a conflict before the initializer writes anything. Explicit
replacement (`--overwrite`) backs up old content under
`.nouc-studio/bootstrap-backups/`, which is locally ignored by Git.
