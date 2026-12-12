# Public data and generated artifacts

Only publish material that was deliberately prepared for public use. A local
file, an ignored directory, and a synthetic-looking filename do not establish
permission to publish its contents.

## Use the isolated walkthrough

Run `uv run python examples/offline_walkthrough.py` for the documented public
example. It reads one named synthetic CSV, disables `.env` loading and optional
LLM calls, runs natively on Marimo 0.26+, and verifies a multi-state
`marimo-export` recording plus zero-CDN offline HTML viewer. Generated output
stays under ignored `dist/` by default. A custom `--output` directory needs its
own Git exclusion.

Keep real inputs in an ignored `private/` directory or outside the checkout.
Do not point a demo at a parent directory containing personal files: directory
ingestion can discover more than the intended source. Do not use user input
folders or historical tester material to create public examples.

## Inspect the complete artifact boundary

| Material | Why it needs review |
| --- | --- |
| `.env`, tokens, and provider URLs | Credentials or private infrastructure |
| `.nouc-studio/friction/journal.jsonl` | Project-local friction log (gitignored via `.nouc-studio/friction/.gitignore`, never copied into builds or packages) |
| `evidence/lineage_graph.json`, `evidence/lineage_traces.json` | Source coordinates, SHA-256 hashes, values, snippets, and assumptions |
| `evidence/qa_report.json`, `evidence/acceptance_checks.json`, `pipeline_report.json` | User need, input manifest, check outcomes, and diagnostics |
| `data/*.parquet` and `app.py` | Copied input values, column schemas, and titles |
| `recording/` (`marimo-export` Recording v1) & `*_offline_report.html` | Captured JSON summaries, Arrow tables, QA checks, and proof strings across states |
| Browser recordings, screenshots, and logs | Rendered data, session URLs, or diagnostic details |
| DOCX, PPTX, XLSX, PDF, and images | Embedded authorship, comments, hidden content, and metadata |

The retired dual-tier failure memory store (`adaptive_memory_snapshot.json`,
`.insights/memory/`, `~/.nouc-studio/memory/`) no longer exists in the codebase
or generated outputs, removing cross-project episode leakage by construction.
Offline mode still does not redact business data from generated tables,
recordings, or evidence JSONs; review every generated artifact before sharing.

## Review before a commit or push

Inspect filenames before opening or staging files. Select intended files
explicitly; avoid bulk staging a workspace with business inputs.

```bash
git status --short
git diff --stat
git diff --cached --name-only
git diff --cached --check
git diff --cached
git ls-files .env private .nouc-studio/friction
git check-ignore private/example.csv dist/public-example/app.py .nouc-studio/friction/journal.jsonl
```

The `git ls-files` command should list no private files. Review names, contact
details, identifying paths, credentials, and copied client material in the actual
diff. A text scan is only one check: it misses binary metadata and contextual
personal information. Never paste a detected secret into an issue or report.

Ignoring a file does not untrack an existing copy or remove previous commits.
Inspect Git history separately when making an existing repository public. If a
credential was exposed, replace it through its issuer and assess the historical
copies.

## Python distributions

`pyproject.toml` uses explicit source-distribution paths; `scripts/release.py`
restricts which example files may enter an archive. Preserve those allowlists.
Adding a blanket `examples/` or workspace include would broaden the public
artifact boundary to unrelated inputs.

The wheel contains runtime code and the seven bundled agent instructions/skills.
The source distribution also includes selected docs, executable public examples,
and synthetic test fixtures. Generated apps, recordings, local friction logs,
and private input folders remain excluded. Follow the [publishing guide](publishing.md)
for a local package build and inspection.
