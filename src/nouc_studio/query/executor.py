"""Single canonical bounded, read-only DuckDB SQL executor over registered Polars tables.

Both the Python API (`execute_readonly_sql`, `BoundedQueryExecutor`) and every
generated standalone Marimo notebook execute the exact same canonical validation
and DuckDB execution source exported via `export_standalone_readonly_sql_source()`.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

import duckdb
import polars as pl
from pydantic import BaseModel, Field


class QueryExecutionResult(BaseModel):
    """Structured result of a bounded read-only SQL query."""

    question: str
    sql_query: str
    polars_equivalent: str
    explanation: str
    row_count: int
    columns: list[str]
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)
    referenced_tables: list[str] = Field(default_factory=list)
    succeeded: bool = True
    error_message: str | None = None


def validate_readonly_sql(sql: str) -> tuple[bool, str | None]:
    """Validate that a SQL string is a single, read-only query without file/admin access."""
    stripped = (sql or "").strip()
    if not stripped:
        return False, "Empty SQL query."

    out: list[str] = []
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch == "-" and i + 1 < n and stripped[i + 1] == "-":
            newline = stripped.find("\n", i + 2)
            i = n if newline == -1 else newline + 1
            out.append(" ")
        elif ch == "/" and i + 1 < n and stripped[i + 1] == "*":
            end = stripped.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
        elif ch == "'":
            i += 1
            while i < n:
                if stripped[i] == "'":
                    if i + 1 < n and stripped[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append("''")
        else:
            out.append(ch)
            i += 1

    normalized = "".join(out).strip()
    if normalized.endswith(";"):
        normalized = normalized[:-1].strip()
    if not normalized:
        return False, "Empty SQL query."
    if ";" in normalized:
        return False, "Multiple SQL statements are not allowed."

    allowed_starts = {"SELECT", "WITH", "SUMMARIZE", "DESCRIBE"}
    first_word = normalized.split()[0].upper()
    if first_word not in allowed_starts:
        return (
            False,
            f"Only single read-only SELECT/WITH/SUMMARIZE/DESCRIBE queries are allowed (got '{first_word}').",
        )

    forbidden_kw = re.compile(
        r"\b("
        r"DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|CREATE|REPLACE|ATTACH|DETACH|COPY|"
        r"INSTALL|LOAD|CALL|PRAGMA|EXPORT|IMPORT|SET|RESET|FORCE|CHECKPOINT|VACUUM|PIVOT_WIDER"
        r")\b",
        re.IGNORECASE,
    )
    forbidden_fn = re.compile(
        r"\b("
        r"read_csv|read_csv_auto|read_parquet|read_json|read_json_auto|read_ndjson|"
        r"read_ndjson_auto|read_text|read_blob|sniff_csv|parquet_scan|parquet_metadata|"
        r"parquet_schema|parquet_file_metadata|glob|duckdb_secrets|duckdb_settings|"
        r"duckdb_extensions|current_setting|getenv|system|shell"
        r")\s*\(",
        re.IGNORECASE,
    )
    if forbidden_kw.search(normalized):
        return False, "Query contains forbidden mutating or administrative SQL keywords."
    if forbidden_fn.search(normalized):
        return False, "Query references forbidden file-reading or host-inspection functions."
    return True, None


def execute_readonly_sql(
    sql: str,
    tables: dict[str, pl.DataFrame],
    *,
    max_rows: int = 500,
) -> tuple[pl.DataFrame, str | None]:
    """Execute a single read-only SQL query in an isolated, external-access-disabled DuckDB engine.

    Applies ``limit(max_rows)`` inside DuckDB before materialization so unbounded
    generators (such as ``SELECT * FROM range(10000000000)``) never exhaust memory.
    """
    is_safe, err = validate_readonly_sql(sql)
    if not is_safe:
        return pl.DataFrame(), err

    clean_sql = sql.strip().rstrip(";").strip()
    try:
        with duckdb.connect(":memory:") as conn:
            for tbl_name, tbl_df in tables.items():
                conn.register(tbl_name, tbl_df)
            conn.execute("SET enable_external_access = false")
            conn.execute("SET lock_configuration = true")
            relation = conn.sql(clean_sql)
            result_df = relation.limit(max_rows).pl() if max_rows > 0 else relation.pl()
    except (duckdb.Error, RuntimeError, ValueError) as exc:
        return pl.DataFrame(), str(exc)
    return result_df, None


def export_standalone_readonly_sql_source() -> str:
    """Return the exact canonical SQL validator and executor decorated for Marimo `@app.function`."""
    validate_src = inspect.getsource(validate_readonly_sql).rstrip()
    execute_src = inspect.getsource(execute_readonly_sql).rstrip()
    return f"@app.function\n{validate_src}\n\n\n@app.function\n{execute_src}"


class BoundedQueryExecutor:
    """Deterministic SQL synthesizer and bounded read-only DuckDB executor over Polars tables."""

    def __init__(self, tables: dict[str, pl.DataFrame]) -> None:
        self.tables = tables

    def synthesize_sql_from_question(
        self,
        question: str,
        default_table: str | None = None,
    ) -> tuple[str, str, str]:
        if not self.tables:
            return "SELECT 1 AS empty", "pl.DataFrame({'empty': [1]})", "No tables registered."

        q_lower = question.lower().strip()
        target_tbl = (
            default_table
            if (default_table and default_table in self.tables)
            else next(iter(self.tables.keys()))
        )
        for tbl_name in self.tables:
            if tbl_name.lower() in q_lower:
                target_tbl = tbl_name
                break

        df = self.tables[target_tbl]
        num_cols = [c for c, dt in zip(df.columns, df.dtypes, strict=False) if dt.is_numeric()]
        cat_cols = [c for c, dt in zip(df.columns, df.dtypes, strict=False) if not dt.is_numeric()]

        if any(q_lower.startswith(prefix) for prefix in ("select ", "with ", "summarize ", "describe ")):
            return (
                question.strip(),
                f"execute_readonly_sql({question.strip()!r}, tables)",
                f"Direct read-only SQL execution against `{target_tbl}`.",
            )

        if (
            any(kw in q_lower for kw in ("sum", "total", "average", "mean", "by ", "group", "par ", "moyenne", "somme"))
            and num_cols
            and cat_cols
        ):
            group_col = next((c for c in cat_cols if c.lower() in q_lower), cat_cols[0])
            val_col = next((c for c in num_cols if c.lower() in q_lower), num_cols[0])
            sql = (
                f'SELECT "{group_col}", '
                f'COUNT(*) AS record_count, '
                f'ROUND(SUM("{val_col}"), 4) AS total_{val_col}, '
                f'ROUND(AVG("{val_col}"), 4) AS avg_{val_col} '
                f'FROM "{target_tbl}" '
                f'GROUP BY "{group_col}" '
                f'ORDER BY total_{val_col} DESC'
            )
            polars_eq = (
                f"{target_tbl}.group_by({group_col!r}).agg([\n"
                f"    pl.len().alias('record_count'),\n"
                f"    pl.col({val_col!r}).sum().round(4).alias('total_{val_col}'),\n"
                f"    pl.col({val_col!r}).mean().round(4).alias('avg_{val_col}'),\n"
                f"]).sort('total_{val_col}', descending=True)"
            )
            explanation = (
                f"Grouped `{target_tbl}` by `{group_col}` and computed count, sum, and mean of `{val_col}`."
            )
            return sql, polars_eq, explanation

        if any(kw in q_lower for kw in ("top", "highest", "max", "plus grand")) and num_cols:
            sort_col = next((c for c in num_cols if c.lower() in q_lower), num_cols[0])
            sql = f'SELECT * FROM "{target_tbl}" ORDER BY "{sort_col}" DESC LIMIT 25'
            polars_eq = f"{target_tbl}.sort({sort_col!r}, descending=True).head(25)"
            explanation = f"Selected top 25 records from `{target_tbl}` ordered by `{sort_col}` descending."
            return sql, polars_eq, explanation

        sql = f'SELECT * FROM "{target_tbl}" LIMIT 50'
        polars_eq = f"{target_tbl}.head(50)"
        explanation = f"Returned first 50 rows of `{target_tbl}` for inspection."
        return sql, polars_eq, explanation

    def execute(
        self,
        question_or_sql: str,
        *,
        default_table: str | None = None,
        max_rows: int = 500,
    ) -> tuple[QueryExecutionResult, pl.DataFrame]:
        sql, polars_eq, explanation = self.synthesize_sql_from_question(
            question_or_sql, default_table=default_table
        )
        res_df, err = execute_readonly_sql(sql, self.tables, max_rows=max_rows)
        if err is not None:
            return (
                QueryExecutionResult(
                    question=question_or_sql,
                    sql_query=sql,
                    polars_equivalent=polars_eq,
                    explanation="Blocked or failed in bounded read-only SQL executor.",
                    row_count=0,
                    columns=[],
                    succeeded=False,
                    error_message=err,
                ),
                pl.DataFrame(),
            )
        referenced = [t for t in self.tables if re.search(rf"\b{re.escape(t)}\b", sql, re.IGNORECASE)]
        return (
            QueryExecutionResult(
                question=question_or_sql,
                sql_query=sql,
                polars_equivalent=polars_eq,
                explanation=explanation,
                row_count=res_df.height,
                columns=list(res_df.columns),
                preview_rows=res_df.head(20).to_dicts(),
                referenced_tables=referenced,
                succeeded=True,
            ),
            res_df,
        )
