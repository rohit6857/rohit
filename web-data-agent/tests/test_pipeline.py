"""End to end on synthetic GA4 data (DuckDB runs the same BigQuery SQL)."""
import pytest

from journey_agent.analyses.base import REGISTRY

# analyses whose defaults need nothing extra
DEFAULT_RUNS = ["kpi_breakdown", "kpi_trend", "period_comparison", "page_scorecard", "transitions",
                "top_paths", "home_page", "service_pages", "friction_signals", "form_analysis",
                "tech_friction", "site_search", "data_quality", "time_to_convert", "channel_paths",
                "cohort_retention", "engagement_depth", "user_frequency", "event_breakdown", "attribution",
                "anomalies", "user_segments", "forecast"]


@pytest.mark.parametrize("name", DEFAULT_RUNS)
def test_every_analysis_runs(demo_ctx, name):
    res = REGISTRY[name].run(demo_ctx)
    assert res.to_llm(5)


def test_sessions_model_shape(demo_ctx):
    df = demo_ctx.runner.query("SELECT COUNT(*) n, COUNT(DISTINCT session_key) k, "
                               "COUNTIF(channel = 'Unassigned') u FROM sessions")
    assert df.n[0] == df.k[0] > 1000
    assert df.u[0] == 0


def test_channel_grouping(demo_ctx):
    df = demo_ctx.runner.query("SELECT source_medium, ANY_VALUE(channel) AS channel FROM sessions GROUP BY 1")
    m = dict(zip(df.source_medium, df.channel))
    assert m["google / cpc"] == "Paid Search"
    assert m["google / organic"] == "Organic Search"
    assert m["(direct) / (none)"] == "Direct"
    assert m["linkedin / paid_social"] == "Paid Social"
    assert m["facebook / social"] == "Organic Social"
    assert m["newsletter / email"] == "Email"
    assert m["gdn / display"] == "Display"
    assert m["chatgpt.com / referral"] == "AI Assistants"
    assert m["www.duckduckgo.com / referral"] == "Organic Search"
    assert m["partner-site.org / referral"] == "Referral"


def test_form_kpis_are_consistent(demo_ctx):
    res = REGISTRY["kpi_breakdown"].run(demo_ctx, dimensions=[])
    r = res.df.iloc[0]
    assert r.form_submitters <= r.form_users <= r.traffic
    assert abs(r.web_to_form_pct - r.form_users / r.traffic) < 1e-9
    assert abs(r.submit_rate - r.web_to_form_pct * r.form_submit_rate) < 1e-9


def test_paid_search_beats_display(demo_ctx):
    df = REGISTRY["kpi_breakdown"].run(demo_ctx, dimensions=["channel"]).df.set_index("channel")
    assert df.loc["Paid Search", "submit_rate"] > df.loc["Display", "submit_rate"]


def test_tech_friction_finds_mobile_safari(demo_ctx):
    df = REGISTRY["tech_friction"].run(demo_ctx).df
    flagged = df[df.suspect]
    assert ((flagged.device_category == "mobile") & (flagged.browser == "Safari")).any()


def test_funnel_is_monotonic(demo_ctx):
    for f in demo_ctx.settings.funnels:
        df = REGISTRY["funnel"].run(demo_ctx, funnel_name=f["name"]).df
        assert df.units.is_monotonic_decreasing
        assert df.step_number.tolist() == list(range(1, len(f["steps"]) + 1))


def test_friction_flags_translation_quick_exits(demo_ctx):
    df = REGISTRY["page_scorecard"].run(demo_ctx).df.set_index("page")
    assert df.loc["/services/translation", "quick_exit_share_of_exits"] == df.quick_exit_share_of_exits.max()


def test_attribution_conserves_conversions(demo_ctx):
    res = REGISTRY["attribution"].run(demo_ctx)
    total = res.summary["conversions"]
    for col in ["first_touch", "last_touch", "linear", "position_based", "time_decay", "markov"]:
        assert res.df[col].sum() == pytest.approx(total, rel=1e-6)


def test_return_model_learns(demo_ctx):
    res = REGISTRY["return_likelihood"].run(demo_ctx, save=False)
    assert res.summary["roc_auc"] > 0.65
    assert res.extra["decile_lift_on_test"]["lift"].iloc[0] > 1.5


def test_conversion_model_runs(demo_ctx):
    res = REGISTRY["conversion_propensity"].run(demo_ctx, save=False, top_n=10)
    assert len(res.extra["top_users"]) == 10
