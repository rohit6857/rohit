"""Website friction: pages that leak, forms that are abandoned, browsers and
devices that under-convert, searches that dead-end, and tracking gaps."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..stats import flag_vs_rest
from .base import Analysis, AnalysisResult, Param, _jsonable_params, date_params, register
from .pages import PageAnalysis, page_filters_param

FRICTION_WEIGHTS = {
    "exit_rate": 1.0,
    "single_page_entrance_rate": 1.0,
    "quick_exit_share_of_exits": 1.5,
    "reload_rate": 1.0,
    "pingpong_rate": 1.0,
    "search_rate": 0.75,
    "not_found_rate": 2.0,
    "custom_friction_rate": 1.5,
    "form_abandon_rate": 1.0,
}


@register
class FrictionSignals(PageAnalysis):
    name = "friction_signals"
    category = "Friction"
    description = (
        "Ranks pages by a traffic-weighted friction score built from exit rate, bounce, quick exits "
        "(exit with under friction.quick_exit_seconds engaged), reloads, ping-pong loops (A>B>A), site "
        "searches, 404s, custom friction events and form abandonment after the page. Returns each page's "
        "main issue so recommendations can be specific.")

    def params(self, settings):
        return date_params() + [
            Param("min_views", "integer", "Minimum views per page.", default=50),
            Param("limit", "integer", "Max rows.", default=30),
            page_filters_param(),
        ]

    def run(self, ctx, **raw):
        from .base import get_analysis

        params = self.coerce(raw, ctx.settings)
        ctx.window(params)
        sc = get_analysis("page_scorecard").run(
            ctx, start_date=params["start_date"], end_date=params["end_date"], level="page_path",
            min_views=params["min_views"], limit=1000, filters=params["filters"])
        df = sc.df.copy()
        res = AnalysisResult(self.name, _jsonable_params(params), df)
        if df.empty:
            res.notes.append("No pages above min_views.")
            return res
        v = df["views"].astype(float)
        df["reload_rate"] = df["reloads"] / v
        df["pingpong_rate"] = df["pingpongs"] / v
        df["search_rate"] = df["site_searches"] / v
        df["not_found_rate"] = df["not_found_views"] / v
        df["custom_friction_rate"] = df["custom_friction_events"] / v
        started = df["sessions_form_start_after"].replace(0, np.nan)
        df["form_abandon_rate"] = 1 - df["sessions_form_submit_after"] / started
        # percentile rank of each signal across pages (0 = best, 1 = worst)
        score = np.zeros(len(df))
        contrib = {}
        for col, w in FRICTION_WEIGHTS.items():
            vals = df[col].astype(float)
            # rank only pages that show the signal; a page with none scores 0 on it
            r = vals.where(vals > 0).rank(pct=True).fillna(0)
            contrib[col] = r * w
            score += contrib[col].to_numpy()
        score /= sum(FRICTION_WEIGHTS.values())
        df["friction_score"] = score
        cdf = pd.DataFrame(contrib)
        df["main_issue"] = cdf.idxmax(axis=1)
        # traffic weighting: friction on busy pages matters more
        df["priority"] = df["friction_score"] * np.log1p(v)
        keep = ["page", "page_group", "views", "friction_score", "priority", "main_issue", "exit_rate",
                "single_page_entrance_rate", "quick_exit_share_of_exits", "avg_engagement_sec",
                "reload_rate", "pingpong_rate", "search_rate", "not_found_rate", "custom_friction_rate",
                "form_abandon_rate", "conversion_rate_after_view"]
        res.df = df.sort_values("priority", ascending=False)[keep].head(params["limit"]).reset_index(drop=True)
        res.summary = {"pages_scored": int(len(df)), "site_session_conversion_rate": sc.summary.get(
            "site_session_conversion_rate")}
        res.notes.append("friction_score is a 0-1 percentile blend relative to the other pages in this window.")
        return res


@register
class FormAnalysis(Analysis):
    name = "form_analysis"
    category = "Friction"
    description = (
        "Form starts, submits, completion (start to submit) rate, form users/submitters and time to "
        "submit per form (form_id, else page), split by a dimension such as device_category or browser. "
        "Flags segments whose completion rate is significantly below the rest.")
    template = "analyses/form_analysis.sql"

    def params(self, settings):
        return date_params() + [
            Param("breakdown", "string", "Session dimension to split by.", default="device_category",
                  enum=["device_category", "browser", "operating_system", "channel", "country", "user_type",
                        "landing_page_group"]),
            Param("min_sessions", "integer", "Minimum sessions per row.", default=10),
        ]

    def template_vars(self, ctx, params):
        v = super().template_vars(ctx, params)
        v["breakdown_col"] = params["breakdown"]
        return v

    def postprocess(self, ctx, params, result):
        if not result.df.empty:
            result.df = flag_vs_rest(result.df, "started_and_submitted", "sessions_started", 30, "completion")
        return result


@register
class TechFriction(Analysis):
    name = "tech_friction"
    category = "Friction"
    description = (
        "Finds browser / OS / device combinations that convert significantly worse than the rest "
        "(a common sign of a broken form, layout or script on that platform). Uses a two-proportion "
        "test with Benjamini-Hochberg correction on form submit rate and web to form %.")
    template = "analyses/kpi_breakdown.sql"

    def params(self, settings):
        return date_params() + [
            Param("dimensions", "array", "Technology dimensions.", default=["device_category", "browser"],
                  items_enum=["device_category", "browser", "operating_system", "language"]),
            Param("min_traffic", "integer", "Ignore rows with less traffic.", default=100),
        ]

    def template_vars(self, ctx, params):
        v = super().template_vars(ctx, params)
        v["filters"] = {}
        return v

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            return result
        df = flag_vs_rest(df, "form_submitters", "form_users", 30, "form_submit")
        df = flag_vs_rest(df, "form_users", "traffic", params["min_traffic"], "web_to_form")
        df["suspect"] = (df["form_submit_vs_rest"] == "below") | (df["web_to_form_vs_rest"] == "below")
        df = df[df["traffic"] >= params["min_traffic"]]
        result.df = df.sort_values(["suspect", "traffic"], ascending=[False, False]).reset_index(drop=True)
        result.summary = {"suspect_segments": int(df["suspect"].sum())}
        return result


@register
class SiteSearch(Analysis):
    name = "site_search"
    category = "Friction"
    description = ("Internal site search terms: volume, exit rate after searching and conversion after. "
                   "Frequent terms reveal content people cannot find in the navigation.")
    template = "analyses/site_search.sql"

    def params(self, settings):
        return date_params() + [Param("limit", "integer", "Max terms.", default=50)]


@register
class DataQuality(Analysis):
    name = "data_quality"
    category = "Data quality"
    description = ("Daily tracking health: direct and unassigned share, sessions without page views, "
                   "unknown country, submits without a form start, 404 views. Run it before trusting a trend.")
    template = "analyses/data_quality.sql"

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            return result
        issues = []
        for col, limit in [("unassigned_share", 0.05), ("no_pageview_share", 0.05),
                           ("country_not_set_share", 0.03), ("submit_without_start_share", 0.2)]:
            m = df[col].astype(float).mean()
            if pd.notna(m) and m > limit:
                issues.append(f"{col} averages {m:.1%} (threshold {limit:.0%})")
        jumps = df["direct_share"].astype(float).diff().abs()
        if (jumps > 0.15).any():
            issues.append("direct_share jumps by more than 15 points on: " +
                          ", ".join(str(d) for d in df.loc[jumps > 0.15, "session_date"]))
        result.summary = {"issues": issues or ["no threshold breaches"]}
        return result
