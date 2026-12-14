"""Build the modelled tables from the raw GA4 export.

Order matters: events_flat -> sessions -> page_views -> user_journeys.
Each model is a SELECT template; this module wraps it in a CREATE TABLE
statement with partitioning and clustering (BigQuery) so analyses scan only
small, pre-shaped tables instead of the nested export.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from .config import Settings
from .runner import QueryRunner
from .sql_render import SqlRenderer

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelSpec:
    name: str
    template: str
    partition_by: str | None
    cluster_by: tuple[str, ...]


MODELS: list[ModelSpec] = [
    ModelSpec("events_flat", "models/events_flat.sql", "event_date", ("event_name", "session_key")),
    ModelSpec("sessions", "models/sessions.sql", "session_date", ("channel", "country", "landing_page_group")),
    ModelSpec("page_views", "models/page_views.sql", "event_date", ("page_group", "channel")),
    ModelSpec("user_journeys", "models/user_journeys.sql", None, ("first_channel", "country")),
]


def wrap_create(settings: Settings, spec: ModelSpec, select_sql: str) -> str:
    table = settings.model_table(spec.name)
    if settings.engine == "duckdb":
        return f"CREATE OR REPLACE TABLE {table} AS\n{select_sql}"
    opts = []
    if spec.partition_by:
        opts.append(f"PARTITION BY {spec.partition_by}")
    if spec.cluster_by:
        opts.append("CLUSTER BY " + ", ".join(spec.cluster_by))
    return f"CREATE OR REPLACE TABLE {table}\n" + "\n".join(opts) + f"\nAS\n{select_sql}"


def render_models(settings: Settings, start_date: dt.date, end_date: dt.date,
                  only: list[str] | None = None) -> dict[str, str]:
    r = SqlRenderer(settings)
    out = {}
    for spec in MODELS:
        if only and spec.name not in only:
            continue
        select_sql = r.render(spec.template, start_date=start_date, end_date=end_date)
        out[spec.name] = wrap_create(settings, spec, select_sql)
    return out


def build_models(settings: Settings, runner: QueryRunner, start_date: dt.date, end_date: dt.date,
                 only: list[str] | None = None) -> list[str]:
    """(Re)build modelled tables for the window. Returns the names built.

    Full refresh of the window keeps sessions that cross midnight and user
    journeys consistent. Schedule it daily (e.g. Cloud Scheduler / cron /
    Airflow) with a rolling window such as the last 400 days.
    """
    built = []
    for name, sql in render_models(settings, start_date, end_date, only).items():
        log.info("building %s", name)
        runner.execute(sql)
        built.append(name)
    return built
