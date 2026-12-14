import datetime as dt
import warnings

import pytest

from journey_agent.analyses.base import Context, load_all
from journey_agent.config import load_settings
from journey_agent.models import build_models
from journey_agent.runner import DuckDBRunner
from journey_agent.synthetic import DEMO_OVERRIDES, generate_events, load_into_duckdb

START, END = dt.date(2026, 9, 1), dt.date(2026, 11, 29)


@pytest.fixture(scope="session")
def demo_ctx():
    warnings.simplefilter("ignore")
    s = load_settings(engine="duckdb", overrides=DEMO_OVERRIDES)
    r = DuckDBRunner(s)
    load_into_duckdb(r.con, generate_events(n_users=3000, start=START, days=90))
    build_models(s, r, START, END)
    load_all()
    return Context(s, r)


@pytest.fixture()
def bq_settings():
    return load_settings()  # the shipped config, with placeholders
