"""Generate clean, self-contained Marimo 0.26+ notebooks with an explicit evidence contract.

Design rules (aligned with marimo-agent-kit, nouc-ux-design, and marimo-export 0.3+):
- PEP 723 metadata targeting marimo>=0.26.1 (no marimo-studio pin, no external CDNs).
- `with app.setup:` holds imports only.
- Pure helper logic lives in `@app.function` definitions so every `@app.cell` stays
  short (< 60 lines) with <= 4 private names and zero unescaped `mo.Html` strings.
- Embeds the exact canonical read-only DuckDB SQL validator & executor exported
  from `nouc_studio.query.executor` (zero duplicate SQL implementations).
- Compute once into typed exports (`metrics_summary`, `metrics_table`, `active_dataset`,
  `selected_trace`, `qa_table`) so native `marimo run`, `marimo-export`, and Python
  readers consume the exact same authoritative results.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.graph.models import MetricLineageTrace
from nouc_studio.query.executor import export_standalone_readonly_sql_source
from nouc_studio.verification.pointblank_qa import PointblankValidationReport


class GeneratedNotebookBundle(BaseModel):
    """Artifacts emitted by the Marimo-first notebook generator (zero Studio coupling)."""

    output_dir: str
    notebook_path: str
    lineage_json_path: str
    traces_json_path: str
    qa_json_path: str
    recording_plan_path: str
    launch_run_command: str
    launch_edit_command: str
    export_recording_command: str
    exported_variables: list[str] = Field(
        default_factory=lambda: [
            "metrics_summary",
            "metrics_table",
            "active_dataset",
            "selected_trace",
            "qa_table",
        ]
    )


def render_notebook_source(
    *,
    app_title: str,
    user_need: str,
    notebook_path: Path,
    data_dir: Path,
    evidence_dir: Path,
) -> str:
    """Render a self-contained PEP 723 Marimo 0.26+ notebook following marimo-agent-kit rules."""
    nb_dir = notebook_path.resolve().parent
    data_rel = Path(os.path.relpath(data_dir.resolve(), nb_dir)).as_posix()
    evidence_rel = Path(os.path.relpath(evidence_dir.resolve(), nb_dir)).as_posix()
    sql_functions_source = export_standalone_readonly_sql_source()

    return f'''# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "marimo>=0.26.1",
#     "polars>=1.20.0",
#     "duckdb>=1.2.0,<2",
#     "pyarrow>=18.0.0",
# ]
# ///

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full", app_title={app_title!r})

with app.setup:
    import html
    import json
    import re
    from pathlib import Path

    import duckdb
    import marimo as mo
    import polars as pl


@app.function
def format_metric_value(val, unit_label: str) -> str:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return f"{{val}} {{unit_label}}".strip()
    num = float(val)
    unit_upper = (unit_label or "").upper()
    if unit_upper == "USD":
        return f"${{num:,.0f}}" if abs(num) >= 100 else f"${{num:,.2f}}"
    if unit_upper == "EUR":
        return f"€{{num:,.0f}}" if abs(num) >= 100 else f"€{{num:,.2f}}"
    if unit_label == "%":
        return f"{{num:,.2f}}%"
    if unit_label in ("rows", "count", "sections"):
        if abs(num - round(num)) < 1e-6:
            return f"{{int(round(num)):,}} {{unit_label}}"
        return f"{{num:,.2f}} {{unit_label}}"
    if not unit_label:
        if abs(num - round(num)) < 1e-6:
            return f"{{int(round(num)):,}}"
        return f"{{num:,.1f}}" if abs(num) >= 1000 else f"{{num:,.2f}}"
    if abs(num) >= 1000:
        return f"{{num:,.1f}} {{unit_label}}".strip()
    return f"{{num:,.2f}} {{unit_label}}".strip()


@app.function
def prioritize_tables(tables: dict) -> list[str]:
    def _rank(name: str) -> tuple[bool, bool, int, int]:
        frame = tables[name]
        is_meta = name.startswith(("doc_", "codebase_")) or name.endswith("_chunks")
        num_count = sum(dtype.is_numeric() for dtype in frame.dtypes)
        return (not is_meta, num_count > 0, num_count, frame.height)

    return sorted(tables, key=_rank, reverse=True)


@app.function
def extract_scalable_columns(lineage_payload: dict) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {{}}
    for node in lineage_payload.get("nodes", []):
        if not isinstance(node, dict):
            continue
        meta = node.get("metadata") or {{}}
        table_id = meta.get("table_id")
        cols = meta.get("scalable_columns")
        if isinstance(table_id, str) and isinstance(cols, list):
            mapping[table_id] = [str(c) for c in cols]
    return mapping


@app.function
def evaluate_scenario(traces: list[dict], shock_pct: float, trust_filter: str) -> tuple[dict, list[dict]]:
    factor = 1.0 + (shock_pct / 100.0)
    rows: list[dict] = []
    cards: list[dict] = []
    for trace in traces:
        metric = trace.get("metric_node", {{}})
        unc = trace.get("propagated_uncertainty", {{}})
        grade = str(unc.get("trust_grade", "C"))
        if trust_filter == "Grade A only" and grade != "A":
            continue
        if trust_filter == "Grades A-B" and grade not in ("A", "B"):
            continue
        raw_val = metric.get("value_preview")
        unit = str(metric.get("unit") or "")
        meta = metric.get("metadata") or {{}}
        is_count = bool(meta.get("is_count", unit in ("rows", "count", "sections")))
        scalable = bool(meta.get("scalable", False)) and not is_count
        ep_pct = unc.get("epistemic_uncertainty_pct")
        method = str(unc.get("uncertainty_method") or "unknown")
        val_rate = unc.get("validation_pass_rate")
        sources = [s.get("label", "") for s in trace.get("upstream_sources", [])]
        caveats = list(unc.get("caveats") or [])

        if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
            numeric_val = round(float(raw_val) * factor, 4) if scalable else float(raw_val)
            display_val = format_metric_value(numeric_val, unit)
            if isinstance(ep_pct, (int, float)):
                delta = abs(numeric_val) * (float(ep_pct) / 100.0)
                range_bounds = [round(numeric_val - delta, 4), round(numeric_val + delta, 4)]
                range_str = (
                    f"[{{format_metric_value(range_bounds[0], unit)}}, "
                    f"{{format_metric_value(range_bounds[1], unit)}}]"
                )
            else:
                range_bounds = None
                range_str = "Unknown"
        else:
            numeric_val = None
            display_val = f"{{raw_val}} {{unit}}".strip()
            range_bounds = None
            range_str = "N/A"

        qa_label = f"{{float(val_rate) * 100.0:.1f}}%" if isinstance(val_rate, (int, float)) else "Unvalidated"
        unc_label = f"±{{float(ep_pct):.2f}}%" if isinstance(ep_pct, (int, float)) else "Unknown"
        scale_status = "Yes" if scalable else ("Fixed (count)" if is_count else "Fixed (non-additive)")
        card = {{
            "metric_id": metric.get("node_id", ""),
            "label": metric.get("label", "Metric"),
            "value": numeric_val if numeric_val is not None else raw_val,
            "display_value": display_val,
            "unit": unit,
            "is_count": is_count,
            "scalable": scalable,
            "trust_grade": grade,
            "uncertainty_method": method,
            "epistemic_uncertainty_pct": ep_pct,
            "heuristic_range": range_bounds,
            "heuristic_range_display": range_str,
            "qa_pass": qa_label,
            "primary_source": sources[0] if sources else "None",
            "caveats": caveats,
        }}
        cards.append(card)
        rows.append(
            {{
                "Metric": card["label"],
                "Value": display_val,
                "Scaled by Scenario": scale_status,
                "Heuristic Range": range_str,
                "Uncertainty": unc_label,
                "Grade": grade,
                "QA Pass": qa_label,
                "Primary Source": card["primary_source"],
                "Caveats": "; ".join(caveats) if caveats else "None",
                "Metric ID": card["metric_id"],
            }}
        )
    summary = {{
        "shock_pct": shock_pct,
        "trust_filter": trust_filter,
        "metric_count": len(cards),
        "metrics": cards,
    }}
    return summary, rows


@app.function
def build_trace_mermaid(trace: dict | None, lineage_edges: list[dict]) -> str:
    lines = [
        "flowchart LR",
        "    classDef sourceNode fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b,stroke-width:2px;",
        "    classDef transformNode fill:#f5f3ff,stroke:#7c3aed,color:#2e1065,stroke-width:2px;",
        "    classDef validationNode fill:#ecfdf5,stroke:#059669,color:#064e3b,stroke-width:2px;",
        "    classDef assumptionNode fill:#fffbeb,stroke:#d97706,color:#78350f,stroke-width:1.5px,stroke-dasharray: 4 2;",
        "    classDef metricNode fill:#1e1b4b,stroke:#4f46e5,color:#ffffff,stroke-width:3px;",
    ]
    kind_map = {{
        "source_file": "sourceNode",
        "source_fragment": "sourceNode",
        "export_artifact": "sourceNode",
        "transform": "transformNode",
        "notebook_cell": "transformNode",
        "code_ast": "transformNode",
        "validation_check": "validationNode",
        "assumption": "assumptionNode",
        "metric": "metricNode",
    }}
    if not trace:
        lines.append('    empty["No metric trace available"]:::sourceNode')
        return "\\n".join(lines)
    step_ids: set[str] = set()
    for step in trace.get("ordered_steps", [])[:30]:
        nid = str(step.get("node_id", ""))
        step_ids.add(nid)
        raw_label = str(step.get("label", "")).replace('"', "'")
        short_label = raw_label[:42] + ("..." if len(raw_label) > 42 else "")
        grade = (step.get("uncertainty") or {{}}).get("trust_grade", "C")
        cls = kind_map.get(str(step.get("kind", "")), "sourceNode")
        lines.append(f'    {{nid}}["{{short_label}} · Grade {{grade}}"]:::{{cls}}')
    for edge in lineage_edges:
        if edge.get("source_id") in step_ids and edge.get("target_id") in step_ids:
            lines.append(f'    {{edge["source_id"]}} -->|{{edge["kind"]}}| {{edge["target_id"]}}')
    return "\\n".join(lines)


{sql_functions_source}


@app.cell
def load_artifacts():
    nb_dir = mo.notebook_dir() or Path(__file__).resolve().parent
    data_directory = nb_dir / {data_rel!r}
    evidence_directory = nb_dir / {evidence_rel!r}
    app_title_text = {app_title!r}
    user_need_text = {user_need!r}

    loaded_tables = {{
        pq.stem: pl.read_parquet(pq)
        for pq in sorted(data_directory.glob("*.parquet"))
    }} if data_directory.exists() else {{}}

    lineage_file = evidence_directory / "lineage_graph.json"
    traces_file = evidence_directory / "lineage_traces.json"
    qa_file = evidence_directory / "qa_report.json"

    lineage_payload = json.loads(lineage_file.read_text(encoding="utf-8")) if lineage_file.exists() else {{"nodes": [], "edges": []}}
    traces_payload = json.loads(traces_file.read_text(encoding="utf-8")) if traces_file.exists() else []
    qa_payload = json.loads(qa_file.read_text(encoding="utf-8")) if qa_file.exists() else []
    scalable_columns_map = extract_scalable_columns(lineage_payload)
    return (
        app_title_text,
        data_directory,
        evidence_directory,
        lineage_payload,
        loaded_tables,
        qa_payload,
        scalable_columns_map,
        traces_payload,
        user_need_text,
    )


@app.cell
def scenario_controls(loaded_tables, traces_payload):
    table_names = prioritize_tables(loaded_tables)
    shock_pct = mo.ui.slider(
        start=-25.0,
        stop=25.0,
        step=5.0,
        value=0.0,
        label="Scenario sensitivity on additive metrics (%)",
    )
    trust_filter = mo.ui.dropdown(
        options=["All grades (A-F)", "Grade A only", "Grades A-B"],
        value="All grades (A-F)",
        label="Trust grade filter",
    )
    dataset_choice = mo.ui.dropdown(
        options=table_names if table_names else ["none"],
        value=table_names[0] if table_names else "none",
        label="Dataset to inspect",
    )
    metric_labels = {{
        f"{{t['metric_node']['label']}} ({{t['metric_node']['node_id']}})": idx
        for idx, t in enumerate(traces_payload)
    }}
    first_metric = next(iter(metric_labels.keys()), "No metrics")
    metric_choice = mo.ui.dropdown(
        options=list(metric_labels.keys()) if metric_labels else ["No metrics"],
        value=first_metric,
        label="Metric lineage to inspect",
        full_width=True,
    )
    return (
        dataset_choice,
        metric_choice,
        metric_labels,
        shock_pct,
        trust_filter,
    )


@app.cell
def compute_scenario(
    dataset_choice,
    loaded_tables,
    scalable_columns_map,
    shock_pct,
    traces_payload,
    trust_filter,
):
    active_shock = float(shock_pct.value or 0.0)
    active_filter = str(trust_filter.value or "All grades (A-F)")
    metrics_summary, metric_rows = evaluate_scenario(traces_payload, active_shock, active_filter)
    metrics_table = pl.DataFrame(metric_rows) if metric_rows else pl.DataFrame()

    selected_name = str(dataset_choice.value or "")
    base_df = loaded_tables.get(selected_name, pl.DataFrame())
    allowed_cols = [
        c for c in scalable_columns_map.get(selected_name, []) if c in base_df.columns
    ]
    factor = 1.0 + (active_shock / 100.0)
    if allowed_cols and base_df.height > 0 and active_shock != 0.0:
        active_dataset = base_df.with_columns(
            [(pl.col(c) * factor).round(4).alias(f"{{c}}_scenario") for c in allowed_cols[:3]]
        )
    else:
        active_dataset = base_df
    return active_dataset, active_shock, metrics_summary, metrics_table


@app.cell
def compute_lineage_and_qa(metric_choice, metric_labels, qa_payload, traces_payload):
    idx = metric_labels.get(str(metric_choice.value or ""), 0)
    selected_trace = traces_payload[idx] if traces_payload and idx < len(traces_payload) else {{}}
    qa_table = pl.DataFrame(qa_payload) if qa_payload else pl.DataFrame()
    return qa_table, selected_trace


@app.cell
def sql_controls(dataset_choice, loaded_tables):
    default_table = str(dataset_choice.value or next(iter(loaded_tables.keys()), "dataset"))
    sql_input = mo.ui.text_area(
        value=f'SELECT * FROM "{{default_table}}" LIMIT 25',
        label="Read-only SQL query (DuckDB, external file access disabled)",
        full_width=True,
        rows=3,
    )
    return (sql_input,)


@app.cell
def overview_view(
    active_dataset,
    active_shock,
    app_title_text,
    dataset_choice,
    metrics_summary,
    metrics_table,
    shock_pct,
    trust_filter,
    user_need_text,
):
    safe_title = html.escape(str(app_title_text))
    safe_need = html.escape(str(user_need_text))
    all_metrics = metrics_summary.get("metrics", [])
    hero_metrics = [m for m in all_metrics if m.get("unit") not in ("rows", "sections")][:3]
    if not hero_metrics:
        hero_metrics = all_metrics[:3]
    row_metrics = [m for m in all_metrics if m.get("unit") == "rows"]
    coverage_note = (
        f" · Coverage: **{{row_metrics[0]['display_value']}}**"
        if row_metrics
        else f" · Preview rows: **{{active_dataset.height}}**"
    )
    stat_cards = [
        mo.stat(
            label=m["label"].split(" — ")[0],
            value=m["display_value"],
            caption=(
                f"Grade {{m['trust_grade']}} · "
                + (
                    f"±{{m['epistemic_uncertainty_pct']:.1f}}% heuristic"
                    if isinstance(m.get("epistemic_uncertainty_pct"), (int, float))
                    else "Uncertainty unknown"
                )
            ),
            bordered=True,
        )
        for m in hero_metrics
    ]
    headline = mo.md(
        f"# {{safe_title}}\\n\\n"
        f"**Objective:** {{safe_need}}\\n\\n"
        f"Active scenario: **{{active_shock:+.1f}}%** (applied only to scalable continuous metrics; counts and rates stay fixed){{coverage_note}}."
    )
    controls_bar = mo.hstack([shock_pct, trust_filter, dataset_choice], widths="equal", wrap=True, gap=0.75)
    cards_row = (
        mo.hstack(stat_cards, widths="equal", wrap=True, gap=0.75)
        if stat_cards
        else mo.callout(mo.md("No metrics match the active trust grade filter."), kind="warn")
    )
    overview_panel = mo.vstack(
        [
            headline,
            controls_bar,
            cards_row,
            mo.ui.table(metrics_table, label="Audited metrics registry", selection=None, page_size=10),
            mo.ui.table(active_dataset.head(100), label=f"Dataset preview ({{dataset_choice.value}})", selection=None, page_size=10),
        ],
        gap=1.0,
    )
    return (overview_panel,)


@app.cell
def lineage_view(lineage_payload, metric_choice, qa_table, selected_trace):
    mermaid_code = build_trace_mermaid(selected_trace, lineage_payload.get("edges", []))
    proof_md = selected_trace.get("natural_language_proof", "*No metric trace available.*")
    steps_df = (
        pl.DataFrame(
            [
                {{
                    "Step": idx + 1,
                    "Kind": step.get("kind", ""),
                    "Node": step.get("label", ""),
                    "Grade": (step.get("uncertainty") or {{}}).get("trust_grade", "C"),
                    "Expression": step.get("code_snippet") or step.get("formula_latex") or "",
                    "Source": str((step.get("coordinates") or {{}}).get("file_path") or "").replace("\\\\", "/"),
                    "SHA-256": str((step.get("coordinates") or {{}}).get("file_hash_sha256") or "")[:12],
                }}
                for idx, step in enumerate(selected_trace.get("ordered_steps", []))
            ]
        )
        if selected_trace
        else pl.DataFrame()
    )
    lineage_panel = mo.vstack(
        [
            mo.md(
                f"## Calculation lineage & data quality\\n\\n"
                f"Lineage graph: **{{len(lineage_payload.get('nodes', []))}}** nodes, "
                f"**{{len(lineage_payload.get('edges', []))}}** edges."
            ),
            metric_choice,
            mo.mermaid(mermaid_code),
            mo.callout(mo.md(proof_md), kind="neutral"),
            mo.ui.table(steps_df, label="Topological calculation steps", selection=None, page_size=10),
            mo.ui.table(qa_table, label="Data quality checks", selection=None, page_size=10),
        ],
        gap=1.0,
    )
    return (lineage_panel,)


@app.cell
def explorer_view(loaded_tables, sql_input):
    sql_result_df, sql_error = execute_readonly_sql(sql_input.value, loaded_tables)
    tables_list = ", ".join(f"`{{name}}`" for name in sorted(loaded_tables)) or "*none*"
    result_block = (
        mo.callout(mo.md(f"**Query rejected or failed:** `{{sql_error}}`"), kind="warn")
        if sql_error
        else mo.ui.table(sql_result_df, label=f"Query result ({{sql_result_df.height}} rows)", selection=None, page_size=15)
    )
    explorer_panel = mo.vstack(
        [
            mo.md(f"## Read-only SQL explorer\\n\\nAvailable tables: {{tables_list}}"),
            sql_input,
            result_block,
        ],
        gap=1.0,
    )
    return (explorer_panel,)


@app.cell
def workspace_nav():
    nav_tabs = mo.ui.tabs(
        {{
            "Overview & scenarios": "",
            "Lineage & quality": "",
            "SQL explorer": "",
        }},
        value="Overview & scenarios",
    )
    nav_tabs
    return (nav_tabs,)


@app.cell
def workspace_view(explorer_panel, lineage_panel, nav_tabs, overview_panel):
    panels = {{
        "Overview & scenarios": overview_panel,
        "Lineage & quality": lineage_panel,
        "SQL explorer": explorer_panel,
    }}
    panels.get(nav_tabs.value, overview_panel)
    return


if __name__ == "__main__":
    app.run()
'''


def _quote_cli_path(path: Path) -> str:
    """Quote a filesystem path safely for PowerShell, cmd.exe, and POSIX shells."""
    escaped = str(path).replace('"', '\\"')
    return f'"{escaped}"'


class NotebookGenerator:
    """Writes evidence JSON artifacts, a clean Marimo 0.26+ notebook, and a marimo-export plan."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.data_dir = output_dir / "data"
        self.evidence_dir = output_dir / "evidence"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

    def generate(
        self,
        *,
        app_title: str,
        user_need: str,
        graph: LineageGraphEngine,
        traces: list[MetricLineageTrace],
        qa_reports: list[PointblankValidationReport],
    ) -> GeneratedNotebookBundle:
        """Persist evidence JSONs, generate `app.py`, and write `recording.plan.yaml`."""
        from nouc_studio.export.recorder import write_default_recording_plan

        lineage_json_path = self.evidence_dir / "lineage_graph.json"
        traces_json_path = self.evidence_dir / "lineage_traces.json"
        qa_json_path = self.evidence_dir / "qa_report.json"
        notebook_path = self.output_dir / "app.py"
        plan_path = self.output_dir / "recording.plan.yaml"

        graph.save_json(lineage_json_path)
        traces_json_path.write_text(
            json.dumps([t.model_dump(mode="json") for t in traces], indent=2),
            encoding="utf-8",
        )
        qa_rows: list[dict[str, Any]] = [
            {
                "Table": report.table_id,
                "Steps": report.step_count,
                "Mean Pass Rate": f"{report.mean_pass_rate * 100.0:.1f}%",
                "Failed Steps": ", ".join(str(s) for s in report.failed_steps) or "None",
                "Status": "PASS" if report.all_passed else "FAIL",
            }
            for report in qa_reports
        ]
        qa_json_path.write_text(json.dumps(qa_rows, indent=2), encoding="utf-8")

        notebook_source = render_notebook_source(
            app_title=app_title,
            user_need=user_need,
            notebook_path=notebook_path,
            data_dir=self.data_dir,
            evidence_dir=self.evidence_dir,
        )
        notebook_path.write_text(notebook_source, encoding="utf-8")
        write_default_recording_plan(plan_path)

        quoted_nb = _quote_cli_path(notebook_path)
        quoted_rec = _quote_cli_path(self.output_dir / "recording")
        return GeneratedNotebookBundle(
            output_dir=str(self.output_dir),
            notebook_path=str(notebook_path),
            lineage_json_path=str(lineage_json_path),
            traces_json_path=str(traces_json_path),
            qa_json_path=str(qa_json_path),
            recording_plan_path=str(plan_path),
            launch_run_command=f"uv run nouc run {quoted_nb}",
            launch_edit_command=f"uv run nouc edit {quoted_nb}",
            export_recording_command=f"uv run nouc export {quoted_nb} --output {quoted_rec} --replace",
        )
