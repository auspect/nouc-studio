"""Security and functional regression tests for the single canonical DuckDB SQL executor."""

from __future__ import annotations

import time
from pathlib import Path

import polars as pl
import pytest

from nouc_studio.graph.engine import LineageGraphEngine
from nouc_studio.notebook.generator import NotebookGenerator
from nouc_studio.query import (
    BoundedQueryExecutor,
    execute_readonly_sql,
    export_standalone_readonly_sql_source,
    validate_readonly_sql,
)


@pytest.fixture
def sample_tables() -> dict[str, pl.DataFrame]:
    return {
        "regional_sales": pl.DataFrame(
            {
                "region": ["EU", "US", "APAC"],
                "sales": [150.0, 240.0, 110.0],
            }
        )
    }


def test_bounded_executor_runs_select_and_question_synthesis(
    sample_tables: dict[str, pl.DataFrame],
) -> None:
    executor = BoundedQueryExecutor(sample_tables)
    resp, out_df = executor.execute("What is the sum of sales by region?")
    assert resp.succeeded
    assert "GROUP BY" in resp.sql_query
    assert out_df.height == 3

    direct_df, err = execute_readonly_sql(
        'SELECT region, sales FROM "regional_sales" WHERE sales > 120 ORDER BY sales DESC',
        sample_tables,
    )
    assert err is None
    assert direct_df["region"].to_list() == ["US", "EU"]


@pytest.mark.parametrize(
    "malicious_sql",
    [
        "DROP TABLE regional_sales",
        "DELETE FROM regional_sales",
        "COPY regional_sales TO 'out.csv'",
        "ATTACH ':memory:' AS other",
        "PRAGMA show_tables",
        "SELECT * FROM regional_sales; DROP TABLE regional_sales",
        "SELECT * FROM regional_sales; SELECT 1",
        "SELECT * FROM read_csv('secret.csv')",
        "SELECT * FROM read_csv_auto('secret.csv')",
        "SELECT * FROM read_parquet('secret.parquet')",
        "SELECT * FROM read_ndjson_auto('secret.ndjson')",
        "SELECT * FROM parquet_file_metadata('secret.parquet')",
        "SELECT * FROM read_text('C:/Windows/win.ini')",
        "SELECT * FROM glob('*')",
        "SELECT * FROM duckdb_extensions()",
        "SELECT getenv('PATH')",
        "SELECT current_setting('enable_external_access')",
        "SELECT system('echo pwn')",
        "SELECT shell('echo pwn')",
        "/* sneaky */ SELECT * FROM read_json('x.json')",
    ],
)
def test_readonly_sql_blocks_mutations_multistatements_and_file_reads(
    sample_tables: dict[str, pl.DataFrame],
    malicious_sql: str,
) -> None:
    is_safe, reason = validate_readonly_sql(malicious_sql)
    assert not is_safe
    assert reason is not None
    df, err = execute_readonly_sql(malicious_sql, sample_tables)
    assert df.height == 0
    assert err is not None


def test_engine_level_external_access_is_disabled_for_direct_file_path_syntax(
    tmp_path: Path,
    sample_tables: dict[str, pl.DataFrame],
) -> None:
    secret_file = tmp_path / "secret.csv"
    secret_file.write_text("k,v\nsecret,123\n", encoding="utf-8")
    sql = f"SELECT * FROM '{secret_file.as_posix()}'"
    df, err = execute_readonly_sql(sql, sample_tables)
    assert df.height == 0
    assert err is not None
    assert "external" in err.lower() or "permission" in err.lower() or "access" in err.lower() or "catalog" in err.lower()


def test_range_1e10_is_bounded_inside_duckdb_without_full_materialization(
    sample_tables: dict[str, pl.DataFrame],
) -> None:
    """Ensure LIMIT is pushed into DuckDB before Polars materialization on large generators."""
    t0 = time.perf_counter()
    df, err = execute_readonly_sql("SELECT * FROM range(10000000000)", sample_tables, max_rows=500)
    elapsed = time.perf_counter() - t0
    assert err is None
    assert df.height == 500
    assert elapsed < 5.0


def test_generated_notebook_embeds_exact_canonical_sql_executor_source(tmp_path: Path) -> None:
    """Ensure generated app.py embeds byte-for-byte identical canonical SQL executor source."""
    generator = NotebookGenerator(output_dir=tmp_path / "single_sql")
    bundle = generator.generate(
        app_title="SQL Single Source Check",
        user_need="Verify canonical SQL source",
        graph=LineageGraphEngine(),
        traces=[],
        qa_reports=[],
    )
    app_source = Path(bundle.notebook_path).read_text(encoding="utf-8")
    canonical = export_standalone_readonly_sql_source()
    assert canonical in app_source
