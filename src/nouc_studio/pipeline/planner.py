"""Deterministic metric planning with unified additivity/count rules and optional LLM enrichment."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any

import polars as pl
from pydantic import BaseModel, Field, StringConstraints

from nouc_studio.ingestion.pipeline import IngestionManifest
from nouc_studio.ingestion.tabular import TabularArtifact

_ACRONYMS = {
    "arr", "mrr", "usd", "eur", "pct", "cac", "ltv", "ndr", "sla", "gpu", "llm",
    "kv", "pfs", "orr", "ctdna", "ir", "ae", "roi", "ebitda", "cogs", "id", "qa", "ms",
}

NON_ADDITIVE_TOKENS = frozenset({
    "pct", "percent", "percentage", "rate", "ratio", "share", "bps",
    "latency", "duration", "elapsed", "ms", "seconds", "secs", "minutes",
    "hours", "days", "months", "years", "per", "price", "avg", "average",
    "mean", "median", "weight", "score", "index", "confidence", "margin",
})

COUNT_TOKENS = frozenset({
    "count", "cnt", "num", "nbr", "qty", "quantity", "rows", "records",
    "items", "units", "customers", "customer", "clients", "client",
    "users", "user", "accounts", "account", "orders", "order",
    "transactions", "tx", "tickets", "ticket", "requests", "request",
    "headcount", "employees", "employee", "staff", "seats", "seat",
    "patients", "patient", "enrolled", "enrollments", "cohort", "cohorts",
    "logos", "logo", "visits", "visit", "visitors", "visitor",
    "sessions", "session", "impressions", "impression", "downloads", "download",
    "signups", "signup", "attendees", "attendee", "participants", "participant",
    "clicks", "click", "events", "event", "leads", "deals", "members",
    "subscribers", "subscriptions", "subscription", "invoices", "invoice",
    "shipments", "shipment", "deliveries", "delivery", "bookings", "booking",
    "instances", "nodes", "pods", "gpus", "cpus", "cores",
    "devices", "device", "servers", "server", "hosts", "host",
    "jobs", "job", "alerts", "alert", "messages", "message",
    "students", "student", "stores", "store", "batches", "batch",
    "skus", "sku", "products", "product",
    "tokens", "calls", "queries", "errors", "failures", "incidents",
    "bugs", "issues", "cases", "samples", "subjects", "people", "persons",
    "sections",
})

CONTINUOUS_MAGNITUDE_TOKENS = frozenset({
    "revenue", "cost", "costs", "spend", "spending", "sales", "amount",
    "budget", "profit", "income", "arr", "mrr", "usd", "eur", "gbp",
    "cogs", "opex", "capex", "expense", "expenses", "ebitda", "gmv",
    "value", "balance", "fee", "fees", "salary", "payroll", "savings",
    "gross", "net", "bytes", "kb", "mb", "gb", "tb", "kwh", "mw", "kg",
})

_MONTY_RAW_VALUES_MAX_ROWS = 10_000


def _column_tokens(col_name: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", col_name.lower()))


def is_integer_dtype(dtype: str | None) -> bool:
    """Return True if a Polars dtype string represents an integer type."""
    if not dtype:
        return False
    low = dtype.lower()
    return low.startswith(("int", "uint"))


def humanize_identifier(raw: str) -> str:
    """Convert a snake_case identifier like 'expansion_arr_usd' into 'Expansion ARR (USD)'."""
    tokens = [t for t in re.split(r"[_\-\s]+", raw.strip()) if t]
    if not tokens:
        return raw
    formatted: list[str] = []
    suffix_unit = ""
    if len(tokens) > 1 and tokens[-1].lower() in ("usd", "eur", "pct", "ms", "months", "days"):
        last = tokens.pop().lower()
        suffix_unit = {
            "usd": "(USD)",
            "eur": "(EUR)",
            "pct": "(%)",
            "ms": "(ms)",
            "months": "(Months)",
            "days": "(Days)",
        }[last]
    for tok in tokens:
        low = tok.lower()
        formatted.append(low.upper() if low in _ACRONYMS else tok.capitalize())
    return f"{' '.join(formatted)} {suffix_unit}".strip()


def is_non_additive_measure(col_name: str) -> bool:
    """Conservatively detect measures whose row values must not be summed or percentage-scaled."""
    tokens = _column_tokens(col_name)
    return bool(tokens & NON_ADDITIVE_TOKENS) or any(re.fullmatch(r"p\d{2,3}", token) for token in tokens)


def _column_is_non_negative_integer_valued(parquet_path: str, col_name: str) -> bool:
    """Return True when a Parquet numeric column has >=1 non-null value and all are non-negative integers.

    Catches count columns stored as floats (e.g. from Excel workbooks or CSVs with nulls).
    """
    pq = Path(parquet_path)
    if not pq.is_file():
        return False
    series = pl.read_parquet(pq, columns=[col_name])[col_name].drop_nulls()
    if series.len() == 0:
        return False
    if series.dtype.is_integer():
        min_val = series.min()
        return isinstance(min_val, (int, float)) and min_val >= 0
    if series.dtype.is_float():
        if not bool(series.is_finite().all()):
            return False
        non_neg = series >= 0.0
        whole = (series - series.floor()) == 0.0
        return bool((non_neg & whole).all())
    return False


def is_count_measure(
    col_name: str,
    dtype: str | None = None,
    *,
    integer_valued: bool = False,
) -> bool:
    """Detect discrete count columns that must not be scaled by percentage scenario shocks.

    Counts include explicit entity-count names (``customers``, ``orders``,
    ``visitors_total``, ``headcount``, ``enrolled_patients``, ``monthly_requests_k``, etc.)
    plus unrecognized integer or non-negative whole-number float columns that do not carry
    a continuous/monetary magnitude name.
    """
    if is_non_additive_measure(col_name):
        return False
    tokens = _column_tokens(col_name)
    if tokens & COUNT_TOKENS:
        return True
    return (is_integer_dtype(dtype) or integer_valued) and not (tokens & CONTINUOUS_MAGNITUDE_TOKENS)


def is_scalable_column(
    col_name: str,
    dtype: str | None = None,
    *,
    integer_valued: bool = False,
) -> bool:
    """Single source of truth for whether a column may scale under a percentage scenario shock.

    Non-additive measures (rates, ratios, latencies, prices, weights) and detected counts
    (discrete entities or unrecognized integer/whole-number columns) are never scaled.
    """
    return (not is_non_additive_measure(col_name)) and (
        not is_count_measure(col_name, dtype, integer_valued=integer_valued)
    )


def scalable_columns_for_table(tbl: TabularArtifact) -> list[str]:
    """Return the exact list of columns on ``tbl`` permitted to scale under scenario shocks."""
    return [
        col_name
        for col_name in tbl.numeric_summary
        if is_scalable_column(
            col_name,
            tbl.dtypes.get(col_name),
            integer_valued=_column_is_non_negative_integer_valued(tbl.parquet_path, col_name),
        )
    ]


def infer_unit(
    col_name: str,
    aggregation: str,
    dtype: str | None = None,
    *,
    integer_valued: bool = False,
) -> str:
    """Infer an honest unit from column metadata, or ``''`` when no real unit is known."""
    _ = aggregation
    low = col_name.lower()
    if low.endswith("_usd") or "usd" in low:
        return "USD"
    if low.endswith("_eur") or "eur" in low:
        return "EUR"
    if low.endswith("_pct") or "pct" in low or "rate" in low or "margin" in low or "share" in low:
        return "%"
    if low.endswith("_ms") or "latency" in low:
        return "ms"
    if low.endswith("_months") or "months" in low:
        return "months"
    if low.endswith("_days") or "days" in low:
        return "days"
    if is_count_measure(col_name, dtype, integer_valued=integer_valued):
        return "count"
    return ""


class EpistemicAssumption(BaseModel):
    """A concise, validated assumption returned by optional LLM enrichment."""

    output: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class MetricSpec(BaseModel):
    """Explicit specification for a computed, provenance-tracked metric."""

    metric_id: str
    label: str
    table_id: str
    column_name: str
    aggregation: str = Field(description="sum, mean, max, min, count, or ratio")
    unit: str = ""
    is_count: bool = Field(
        default=False,
        description="True when this metric represents a discrete count (never scaled under percentage shocks).",
    )
    scalable: bool = Field(
        default=False,
        description="Whether a percentage scenario shock meaningfully scales this metric (False for counts & non-additive measures).",
    )
    exploratory: bool = Field(
        default=True,
        description="True when generated by the generic exploratory planner rather than explicit domain rules.",
    )
    formula_latex: str
    polars_code: str
    monty_expression: str
    monty_inputs: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    epistemic_uncertainty_pct: float | None = 1.5


def _load_non_null_values(parquet_path: str, col_name: str, row_count: int) -> list[float] | None:
    """Load raw numeric values for real Monty execution when the table fits within sandbox bounds."""
    if row_count <= 0 or row_count > _MONTY_RAW_VALUES_MAX_ROWS:
        return None
    pq = Path(parquet_path)
    if not pq.is_file():
        return None
    series = pl.read_parquet(pq, columns=[col_name])[col_name].drop_nulls()
    if series.len() == 0:
        return None
    return [float(v) for v in series.to_list()]


def plan_exploratory_metrics(
    *,
    user_need: str,
    manifest: IngestionManifest,
    llm_model: str = "offline",
) -> tuple[list[MetricSpec], list[str]]:
    """Plan conservative exploratory summaries without inventing business formulas.

    Returns ``(metric_specs, warnings)``. Primary numeric summaries appear before
    table record counts so hero displays highlight analytical metrics rather than
    dataset metadata. Optional LLM enrichment requires the ``llm`` extra and
    surfaces any failure as an explicit warning rather than silently swallowing
    exceptions.
    """
    specs: list[MetricSpec] = []
    warnings: list[str] = []
    code_metadata_path = (
        Path(manifest.code_symbols_parquet).resolve() if manifest.code_symbols_parquet else None
    )

    for tbl in manifest.tabular_artifacts:
        if code_metadata_path is not None and Path(tbl.parquet_path).resolve() == code_metadata_path:
            continue
        t_id = tbl.table_id
        human_tbl = humanize_identifier(t_id)

        for col_name, stats in list(tbl.numeric_summary.items())[:3]:
            safe_col = re.sub(r"[^a-zA-Z0-9_]+", "_", col_name.lower()).strip("_")
            human_col = humanize_identifier(col_name)
            latex_col = re.sub(r"[^a-zA-Z0-9 ]+", " ", human_col).strip()
            col_dtype = tbl.dtypes.get(col_name)
            col_null_ratio = tbl.null_ratios.get(col_name, 0.0)
            base_unc = round(1.5 + col_null_ratio * 25.0, 2)
            non_additive = is_non_additive_measure(col_name)
            integer_valued = _column_is_non_negative_integer_valued(tbl.parquet_path, col_name)
            count_col = is_count_measure(col_name, col_dtype, integer_valued=integer_valued)
            col_scalable = is_scalable_column(col_name, col_dtype, integer_valued=integer_valued)
            raw_values = _load_non_null_values(tbl.parquet_path, col_name, tbl.row_count)

            if not non_additive:
                if raw_values is not None:
                    sum_expr = "round(sum(values), 4)"
                    sum_inputs: dict[str, Any] = {"values": raw_values}
                else:
                    sum_expr = "round(col_sum, 4)"
                    sum_inputs = {"col_sum": stats["sum"]}

                specs.append(
                    MetricSpec(
                        metric_id=f"metric_{t_id}_sum_{safe_col}",
                        label=f"Total {human_col} — {human_tbl}",
                        table_id=t_id,
                        column_name=col_name,
                        aggregation="sum",
                        unit=infer_unit(col_name, "sum", col_dtype, integer_valued=integer_valued),
                        is_count=count_col,
                        scalable=col_scalable,
                        formula_latex=rf"\Sigma_{{\text{{{latex_col}}}}} = \sum_{{i=1}}^{{N}} x_{{i,\text{{{latex_col}}}}}",
                        polars_code=f"{t_id}[{col_name!r}].drop_nulls().sum()",
                        monty_expression=sum_expr,
                        monty_inputs=sum_inputs,
                        assumptions=[
                            f"Null values ({col_null_ratio * 100:.1f}%) in '{col_name}' contribute zero to the aggregate total.",
                            f"Objective context: {user_need[:100]}",
                        ],
                        epistemic_uncertainty_pct=base_unc,
                    )
                )

            if raw_values is not None:
                mean_expr = "round(sum(values) / len(values), 4)"
                mean_inputs: dict[str, Any] = {"values": raw_values}
            else:
                mean_expr = "round(col_mean, 4)"
                mean_inputs = {"col_mean": stats["mean"]}

            specs.append(
                MetricSpec(
                    metric_id=f"metric_{t_id}_mean_{safe_col}",
                    label=f"Descriptive Mean {human_col} — {human_tbl}",
                    table_id=t_id,
                    column_name=col_name,
                    aggregation="mean",
                    unit=infer_unit(col_name, "mean", col_dtype, integer_valued=integer_valued),
                    is_count=count_col,
                    scalable=col_scalable,
                    formula_latex=rf"\mu_{{\text{{{latex_col}}}}} = \frac{{1}}{{N}} \sum_{{i=1}}^{{N}} x_{{i,\text{{{latex_col}}}}}",
                    polars_code=f"{t_id}[{col_name!r}].drop_nulls().mean()",
                    monty_expression=mean_expr,
                    monty_inputs=mean_inputs,
                    assumptions=[
                        f"Unweighted arithmetic mean of non-null source rows; missing values ({col_null_ratio * 100:.1f}%) are excluded.",
                        "Descriptive summary only; not a pooled percentile, weighted portfolio rate, or inferred business KPI.",
                    ],
                    epistemic_uncertainty_pct=round(base_unc + 1.0, 2),
                )
            )

        specs.append(
            MetricSpec(
                metric_id=f"metric_{t_id}_row_count",
                label=f"{human_tbl} — Total Records",
                table_id=t_id,
                column_name="*",
                aggregation="count",
                unit="rows",
                is_count=True,
                scalable=False,
                formula_latex=r"N_{\text{rows}} = \sum_{i=1}^{N} 1",
                polars_code=f"{t_id}.height",
                monty_expression="row_count",
                monty_inputs={"row_count": tbl.row_count},
                assumptions=[
                    f"Source table '{t_id}' ({tbl.cell_range}) represents the observed population for this slice."
                ],
                epistemic_uncertainty_pct=None,
            )
        )

    if manifest.document_artifacts:
        total_chunks = sum(len(d.chunks) for d in manifest.document_artifacts)
        first_doc = manifest.document_artifacts[0]
        specs.append(
            MetricSpec(
                metric_id="metric_document_evidence_chunks",
                label="Extracted Document Evidence Sections",
                table_id=first_doc.doc_id,
                column_name="chunks",
                aggregation="count",
                unit="sections",
                is_count=True,
                scalable=False,
                formula_latex=r"N_{\text{chunks}} = \sum_{d \in D} |C_d|",
                polars_code="sum(len(d.chunks) for d in document_artifacts)",
                monty_expression="total_chunks",
                monty_inputs={"total_chunks": total_chunks},
                assumptions=["Document text extraction preserves semantic section boundaries."],
                epistemic_uncertainty_pct=None,
            )
        )

    llm_enabled = llm_model.lower() != "offline" and (
        llm_model.startswith("ollama:")
        or any(
            os.environ.get(k)
            for k in (
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "OPENAI_API_KEY",
                "ANTHROPIC_API_KEY",
                "GITHUB_TOKEN",
                "OPENAI_BASE_URL",
                "OLLAMA_BASE_URL",
            )
        )
    )
    if llm_enabled:
        try:
            import importlib

            pydantic_ai = importlib.import_module("pydantic_ai")
            agent = pydantic_ai.Agent(
                llm_model,
                output_type=EpistemicAssumption,
                system_prompt="Provide one concise epistemic assumption to watch out for given the user need.",
            )
            run_res = agent.run_sync(f"User need: {user_need}")
            extra_assumption = run_res.output.output
            if extra_assumption and specs:
                specs[0].assumptions.append(f"[LLM Note] {extra_assumption}")
        except ImportError:
            warnings.append(
                f"Optional LLM model '{llm_model}' requested, but the 'llm' extra (pydantic-ai) is not installed."
            )
        except Exception as exc:
            warnings.append(f"Optional LLM assumption enrichment failed ({type(exc).__name__}): {exc}")

    return specs, warnings
