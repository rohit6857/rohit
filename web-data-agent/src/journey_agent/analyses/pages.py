"""Page performance: scorecards, home page, service pages, next pages, paths."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .base import Analysis, AnalysisResult, Param, _jsonable_params, date_params, register

PAGE_FILTERABLE = ["channel", "source_medium", "campaign", "country", "device_category", "browser",
                   "user_type", "landing_page_group"]


def page_filters_param() -> Param:
    return Param("filters", "object", "Optional equality filters. Allowed keys: " + ", ".join(PAGE_FILTERABLE) + ".",
                 default={})


class PageAnalysis(Analysis):
    def coerce(self, raw, settings):
        # page-level analyses filter on the page_views model, which has fewer columns
        filters = raw.get("filters") or {}
        bad = set(filters) - set(PAGE_FILTERABLE)
        if bad:
            raise ValueError(f"Filter keys {sorted(bad)} not allowed here. Use: {PAGE_FILTERABLE}")
        raw = dict(raw)
        raw.pop("filters", None)
        out = super().coerce(raw, settings)
        out["filters"] = filters
        return out


def _add_lift(df: pd.DataFrame, rate_col: str, ctx_rate: float | None) -> pd.DataFrame:
    if ctx_rate:
        df[f"{rate_col}_index"] = df[rate_col] / ctx_rate  # 1.0 = site average
    return df


def _site_conversion_rate(ctx, params) -> float | None:
    sql = ctx.renderer.render_string(
        "{% import '_macros.sql' as m %}SELECT SAFE_DIVIDE(COUNTIF(converted), COUNT(*)) AS r "
        "FROM {{ model('sessions') }} WHERE {{ m.window('session_date', start_date, end_date) }}",
        **params)
    v = ctx.runner.query(sql)["r"].iloc[0]
    return float(v) if pd.notna(v) else None


@register
class PageScorecard(PageAnalysis):
    name = "page_scorecard"
    category = "Page performance"
    description = (
        "Scorecard per page or page group: views, users, entrances, exit rate, single-page entrance "
        "(bounce) rate, engagement time, 90% scroll rate, quick exits, form starts/submits and conversion "
        "after viewing, 404s, reloads, ping-pong loops, searches. Includes a conversion index vs the "
        "site average (1.0 = average). Use page_group='Service' for service pages.")
    template = "analyses/page_scorecard.sql"

    def params(self, settings):
        return date_params() + [
            Param("level", "string", "Group rows by page path or page group.", default="page_path",
                  enum=["page_path", "page_group"]),
            Param("page_group", "string", "Only pages in this group.", enum=lambda s: s.page_groups),
            Param("page_regex", "string", "Only paths matching this RE2 regex."),
            Param("min_views", "integer", "Minimum views for a row.", default=30),
            Param("limit", "integer", "Max rows.", default=100),
            page_filters_param(),
        ]

    def postprocess(self, ctx, params, result):
        site = _site_conversion_rate(ctx, params)
        result.summary["site_session_conversion_rate"] = site
        if not result.df.empty:
            result.df = _add_lift(result.df, "conversion_rate_after_view", site)
        return result


@register
class NextPages(PageAnalysis):
    name = "next_pages"
    category = "Journeys & paths"
    description = "Where visitors go next after a page or page group (including exits), with conversion after."
    template = "analyses/next_pages.sql"

    def params(self, settings):
        return date_params() + [
            Param("page_path", "string", "Exact page path, e.g. '/' or '/services/editing'."),
            Param("page_group", "string", "Or a page group.", enum=lambda s: s.page_groups),
            Param("level", "string", "Show next page paths or next page groups.", default="page_path",
                  enum=["page_path", "page_group"]),
            Param("limit", "integer", "Max rows.", default=25),
            page_filters_param(),
        ]

    def postprocess(self, ctx, params, result):
        df = result.df
        if not df.empty:
            df["share"] = df["views"] / df["views"].sum()
        return result


@register
class Transitions(PageAnalysis):
    name = "transitions"
    category = "Journeys & paths"
    description = "Page-group transition matrix (entrance -> group -> group -> exit) for journey maps and Sankey charts."
    template = "analyses/transitions.sql"

    def params(self, settings):
        return date_params() + [page_filters_param()]

    def postprocess(self, ctx, params, result):
        df = result.df
        if not df.empty:
            df["share_of_from"] = df["transitions"] / df.groupby("from_group")["transitions"].transform("sum")
            result.df = df.sort_values(["from_group", "transitions"], ascending=[True, False]).reset_index(drop=True)
        return result


@register
class TopPaths(PageAnalysis):
    name = "top_paths"
    category = "Journeys & paths"
    description = "Most common in-session navigation paths (by page group or page), with conversion rate per path."
    template = "analyses/top_paths.sql"

    def params(self, settings):
        return date_params() + [
            Param("level", "string", "Path made of page groups or page paths.", default="page_group",
                  enum=["page_group", "page_path"]),
            Param("max_steps", "integer", "Truncate paths after this many steps.", default=5),
            Param("min_sessions", "integer", "Minimum sessions per path.", default=20),
            Param("limit", "integer", "Max rows.", default=40),
            page_filters_param(),
        ]


class _Composite(Analysis):
    """Runs other analyses and stitches the results together."""

    def sub(self, ctx, name, **kw):
        from .base import get_analysis

        return get_analysis(name).run(ctx, **kw)


@register
class HomePage(_Composite, PageAnalysis):
    name = "home_page"
    category = "Page performance"
    description = (
        "Home page health check: scorecard of the Home group, where home visitors go next, KPIs of "
        "sessions landing on home vs elsewhere, and home landing performance by channel and device.")

    def params(self, settings):
        return date_params() + [
            Param("home_group", "string", "Page group used as the home page.", default="Home",
                  enum=lambda s: s.page_groups),
            page_filters_param(),
        ]

    def run(self, ctx, **raw):
        params = self.coerce(raw, ctx.settings)
        ctx.window(params)
        w = {"start_date": params["start_date"], "end_date": params["end_date"]}
        g, f = params["home_group"], params["filters"]
        score = self.sub(ctx, "page_scorecard", level="page_group", page_group=g, min_views=1, filters=f, **w)
        nxt = self.sub(ctx, "next_pages", page_group=g, level="page_group", filters=f, **w)
        land = self.sub(ctx, "kpi_breakdown", dimensions=["landing_page_group"], filters=f, **w)
        by_ch = self.sub(ctx, "kpi_breakdown", dimensions=["channel", "device_category"],
                         filters={**f, "landing_page_group": g}, **w)
        res = AnalysisResult(self.name, _jsonable_params(params), score.df,
                             extra={"next_step_from_home": nxt.df,
                                    "landing_group_kpis": land.df,
                                    "home_landing_by_channel_device": by_ch.df})
        res.summary = score.summary
        return res


@register
class ServicePages(_Composite, PageAnalysis):
    name = "service_pages"
    category = "Page performance"
    description = (
        "Service page performance: per-page scorecard for the Service group, next steps from service "
        "pages, and form KPIs for sessions that land on a service page by channel.")

    def params(self, settings):
        return date_params() + [
            Param("service_group", "string", "Page group holding service pages.", default="Service",
                  enum=lambda s: s.page_groups),
            Param("min_views", "integer", "Minimum views per page.", default=20),
            page_filters_param(),
        ]

    def run(self, ctx, **raw):
        params = self.coerce(raw, ctx.settings)
        ctx.window(params)
        w = {"start_date": params["start_date"], "end_date": params["end_date"]}
        g, f = params["service_group"], params["filters"]
        score = self.sub(ctx, "page_scorecard", page_group=g, min_views=params["min_views"], filters=f, **w)
        nxt = self.sub(ctx, "next_pages", page_group=g, level="page_group", filters=f, **w)
        land = self.sub(ctx, "kpi_breakdown", dimensions=["landing_page", "channel"],
                        filters={**f, "landing_page_group": g}, **w)
        res = AnalysisResult(self.name, _jsonable_params(params), score.df,
                             extra={"next_step_from_service": nxt.df, "service_landing_kpis": land.df})
        res.summary = score.summary
        return res
