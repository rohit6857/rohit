"""Every template renders to valid BigQuery SQL with the shipped config."""
import datetime as dt

import pytest
import sqlglot

from journey_agent.analyses.base import REGISTRY, SESSION_DIMENSIONS, load_all
from journey_agent.models import render_models
from journey_agent.sql_render import SqlRenderer, sql_regex, sql_str

W = dict(start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 3, 31))


def parse_bq(sql):
    return sqlglot.parse(sql, read="bigquery")


def test_models_render_and_parse(bq_settings):
    sqls = render_models(bq_settings, **{"start_date": W["start_date"], "end_date": W["end_date"]})
    assert set(sqls) == {"events_flat", "sessions", "page_views", "user_journeys"}
    for name, sql in sqls.items():
        assert "<GA4_PROJECT_ID>" in sql or name != "events_flat"
        parse_bq(sql)
        assert "PARTITION BY" in sql or name == "user_journeys"


def test_events_flat_uses_suffix_filter(bq_settings):
    sql = render_models(bq_settings, W["start_date"], W["end_date"], ["events_flat"])["events_flat"]
    assert "_TABLE_SUFFIX BETWEEN '20260101' AND '20260331'" in sql
    assert "events_*" in sql


def test_intraday_toggle(bq_settings):
    bq_settings.raw["bigquery"]["include_intraday"] = True
    sql = render_models(bq_settings, W["start_date"], W["end_date"], ["events_flat"])["events_flat"]
    assert "'intraday_20260101'" in sql


def test_last_click_strategy(bq_settings):
    bq_settings.raw["channel_grouping"]["source_strategy"] = "last_click_field"
    sql = render_models(bq_settings, W["start_date"], W["end_date"], ["events_flat"])["events_flat"]
    assert "session_traffic_source_last_click.manual_campaign.source" in sql
    parse_bq(sql)


@pytest.mark.parametrize("template", [
    "analyses/kpi_breakdown.sql", "analyses/kpi_trend.sql", "analyses/period_comparison.sql",
    "analyses/funnel.sql", "analyses/page_scorecard.sql", "analyses/next_pages.sql",
    "analyses/transitions.sql", "analyses/top_paths.sql", "analyses/form_analysis.sql",
    "analyses/site_search.sql", "analyses/data_quality.sql", "analyses/time_to_convert.sql",
    "analyses/cohort_retention.sql", "analyses/channel_paths.sql", "analyses/engagement_depth.sql",
    "analyses/event_breakdown.sql", "analyses/user_frequency.sql", "ml/user_features.sql",
    "ml/daily_metrics.sql", "ml/attribution_paths.sql"])
def test_analysis_templates_parse(bq_settings, template):
    r = SqlRenderer(bq_settings)
    f = bq_settings.funnels[0]
    sql = r.render(template, **W, dims=SESSION_DIMENSIONS, dimensions=["channel", "country"],
                   filters={"device_category": "mobile"}, granularity="week", dimension="channel",
                   prev_start=dt.date(2025, 10, 1), prev_end=dt.date(2025, 12, 31), steps=f["steps"],
                   scope=f["scope"], breakdown="channel", max_hours=48, level="page_path",
                   page_group="Service", page_regex=None, page_path="/", min_views=10, limit=50,
                   max_steps=5, min_sessions=5, breakdown_col="device_category", by="first_channel",
                   grain="week", converters_only=False, min_users=5, event_names=["scroll"],
                   cutoff=dt.date(2026, 3, 1), with_label=True, feature_days=60, label_days=30,
                   segment_dim="channel", min_rate_base=100)
    parse_bq(sql)


def test_registry_has_core_use_cases():
    reg = load_all()
    for name in ["kpi_breakdown", "period_comparison", "funnel", "page_scorecard", "home_page",
                 "service_pages", "friction_signals", "tech_friction", "form_analysis", "attribution",
                 "conversion_propensity", "return_likelihood", "forecast", "anomalies", "user_segments"]:
        assert name in reg


def test_quoting_escapes():
    assert sql_str("O'Brien\\x") == "'O\\'Brien\\\\x'"
    assert sql_regex("a'b").startswith("r'(?i)a\\x27b")


def test_filters_reject_unknown_keys(bq_settings):
    with pytest.raises(ValueError):
        REGISTRY["kpi_breakdown"].coerce({"filters": {"1=1; DROP": "x"}}, bq_settings)
    with pytest.raises(ValueError):
        REGISTRY["kpi_breakdown"].coerce({"dimensions": ["not_a_dim"]}, bq_settings)
