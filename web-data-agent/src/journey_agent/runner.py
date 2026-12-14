"""Query runners. BigQuery is the production engine (storage + query only;
no BigQuery ML). DuckDB runs the same SQL, transpiled by sqlglot, for tests
and offline demos on synthetic GA4 data.
"""
from __future__ import annotations

import logging
import re
from typing import Protocol

import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)

_WRITE_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXPORT|LOAD|CALL|EXECUTE)\b",
    re.IGNORECASE,
)


class QueryRefused(RuntimeError):
    pass


class QueryRunner(Protocol):
    settings: Settings

    def query(self, sql: str) -> pd.DataFrame: ...
    def execute(self, sql: str) -> None: ...
    def estimate_bytes(self, sql: str) -> int | None: ...
    def write_dataframe(self, df: pd.DataFrame, table: str) -> None: ...


def assert_read_only(sql: str) -> None:
    """Reject anything that is not a single SELECT / WITH statement."""
    stripped = re.sub(r"--[^\n]*|/\*.*?\*/", "", sql, flags=re.S).strip().rstrip(";")
    if ";" in stripped:
        raise QueryRefused("Only one statement is allowed.")
    if not re.match(r"^(SELECT|WITH)\b", stripped, re.IGNORECASE):
        raise QueryRefused("Only SELECT queries are allowed.")
    if _WRITE_RE.search(stripped):
        raise QueryRefused("Write or DDL keywords are not allowed in ad-hoc queries.")


class BigQueryRunner:
    """Runs queries on BigQuery with a dry-run cost guard on every query."""

    def __init__(self, settings: Settings):
        from google.cloud import bigquery  # imported lazily so tests need no GCP

        self._bq = bigquery
        self.settings = settings
        b = settings.bq
        self.client = bigquery.Client(project=b["billing_project"], location=b.get("location"))
        self.max_bytes = int(b.get("max_bytes_billed", 50_000_000_000))
        self.timeout = int(b.get("query_timeout_seconds", 600))
        self.bytes_processed_total = 0

    def estimate_bytes(self, sql: str) -> int | None:
        cfg = self._bq.QueryJobConfig(dry_run=True, use_query_cache=False)
        job = self.client.query(sql, job_config=cfg)
        return int(job.total_bytes_processed or 0)

    def _guarded_config(self, sql: str):
        est = self.estimate_bytes(sql)
        if est is not None and est > self.max_bytes:
            raise QueryRefused(
                f"Query would scan {est / 1e9:.1f} GB, above the {self.max_bytes / 1e9:.1f} GB limit "
                "(bigquery.max_bytes_billed). Narrow the date range or filters.")
        return self._bq.QueryJobConfig(maximum_bytes_billed=self.max_bytes)

    def query(self, sql: str) -> pd.DataFrame:
        cfg = self._guarded_config(sql)
        job = self.client.query(sql, job_config=cfg)
        df = job.result(timeout=self.timeout).to_dataframe(create_bqstorage_client=True)
        self.bytes_processed_total += int(job.total_bytes_processed or 0)
        log.info("query scanned %.2f GB", (job.total_bytes_processed or 0) / 1e9)
        return df

    def execute(self, sql: str) -> None:
        cfg = self._guarded_config(sql)
        job = self.client.query(sql, job_config=cfg)
        job.result(timeout=self.timeout)
        self.bytes_processed_total += int(job.total_bytes_processed or 0)

    def write_dataframe(self, df: pd.DataFrame, table: str) -> None:
        b = self.settings.bq
        table_id = f"{b['model_project']}.{b['model_dataset']}.{table}"
        cfg = self._bq.LoadJobConfig(write_disposition="WRITE_TRUNCATE")
        self.client.load_table_from_dataframe(df, table_id, job_config=cfg).result()


class DuckDBRunner:
    """Executes BigQuery SQL on DuckDB via sqlglot. Test/demo use only."""

    def __init__(self, settings: Settings, con=None):
        import duckdb

        self.settings = settings
        self.con = con or duckdb.connect()

    @staticmethod
    def transpile(sql: str) -> str:
        import sqlglot

        return ";\n".join(sqlglot.transpile(sql, read="bigquery", write="duckdb"))

    def estimate_bytes(self, sql: str) -> int | None:
        return None

    def query(self, sql: str) -> pd.DataFrame:
        return self.con.execute(self.transpile(sql)).fetchdf()

    def execute(self, sql: str) -> None:
        self.con.execute(self.transpile(sql))

    def write_dataframe(self, df: pd.DataFrame, table: str) -> None:
        self.con.register("_tmp_df", df)
        self.con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM _tmp_df")
        self.con.unregister("_tmp_df")


def make_runner(settings: Settings) -> QueryRunner:
    if settings.engine == "duckdb":
        return DuckDBRunner(settings)
    return BigQueryRunner(settings)
