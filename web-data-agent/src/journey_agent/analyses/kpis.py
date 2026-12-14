"""Core KPI analyses: breakdowns by any dimension, trends, period comparisons.

These cover channel-wise, country-wise, device, landing page, campaign and
new-vs-returning cuts of the form KPIs (traffic, form users, web to form %,
form submit rate, submit rate) plus engagement and conversions.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import numpy as np
import pandas as pd

from ..stats import flag_vs_rest
from .base import (SESSION_DIMENSIONS, Analysis, AnalysisResult, Context, Param, date_params,
                   filters_param, register)

KPI_SORT = ["traffic", "form_users", "form_submitters", "web_to_form_pct", "form_submit_rate",
            "submit_rate", "sessions", "engagement_rate", "session_conversion_rate"]


def _overall(df: pd.DataFrame) -> dict[str, Any]:
    if df.empty:
        return {}
    t, fu, fs = df["traffic"].sum(), df["form_users"].sum(), df["form_submitters"].sum()
    return {
        "traffic_sum_of_rows": int(t), "form_users_sum_of_rows": int(fu), "form_submitters_sum_of_rows": int(fs),
        "web_to_form_pct": fu / t if t else None,
        "form_submit_rate": fs / fu if fu else None,
        "submit_rate": fs / t if t else None,
        "sessions": int(df["sessions"].sum()),
    }


@register
class KpiBreakdown(Analysis):
    name = "kpi_breakdown"
    category = "Core KPIs"
    description = (
        "Form KPIs (traffic, form users, web to form %, form submit rate, submit rate) plus "
        "engagement, conversions and revenue, broken down by up to 3 dimensions such as channel, "
        "country, device_category, landing_page_group, source_medium, campaign, user_type, week. "
        "Each row is flagged as significantly above/below the rest on submit rate and web to form %.")
    template = "analyses/kpi_breakdown.sql"

    def params(self, settings):
        return date_params() + [
            Param("dimensions", "array", "Dimensions to group by (0-3).", default=["channel"],
                  items_enum=list(SESSION_DIMENSIONS)),
            filters_param(),
            Param("sort_by", "string", "Column to sort by (descending).", default="traffic", enum=KPI_SORT),
            Param("limit", "integer", "Max rows returned.", default=50),
        ]

    def template_vars(self, ctx, params):
        if len(params["dimensions"] or []) > 3:
            raise ValueError("Use at most 3 dimensions")
        return super().template_vars(ctx, params)

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            result.notes.append("No sessions in this window and filter.")
            return result
        min_base = int(ctx.settings.get("defaults.min_sessions_for_rates", 100))
        if params["dimensions"]:
            df = flag_vs_rest(df, "form_submitters", "traffic", min_base, "submit_rate")
            df = flag_vs_rest(df, "form_users", "traffic", min_base, "web_to_form")
        df = df.sort_values(params["sort_by"], ascending=False).head(params["limit"]).reset_index(drop=True)
        result.df = df
        result.summary = _overall(result.df)
        result.notes.append(
            "users-based traffic is distinct users per row; a user seen in two rows is counted in both, "
            "so row sums can exceed the true total.")
        return result


@register
class KpiTrend(Analysis):
    name = "kpi_trend"
    category = "Core KPIs"
    description = "Form KPIs and engagement over time (day/week/month), optionally split by one dimension."
    template = "analyses/kpi_trend.sql"

    def params(self, settings):
        return date_params() + [
            Param("granularity", "string", "Time grain.", default="week", enum=["date", "week", "month"]),
            Param("dimension", "string", "Optional split dimension.", enum=[k for k in SESSION_DIMENSIONS
                                                                             if k not in ("date", "week", "month")]),
            filters_param(),
        ]


@register
class PeriodComparison(Analysis):
    name = "period_comparison"
    category = "Core KPIs"
    description = (
        "Compares the window with the previous period of equal length (or the same window last year), "
        "by one dimension, with absolute and relative change and each segment's share of the total "
        "change in form submitters. Use it to answer 'what changed and why'.")
    template = "analyses/period_comparison.sql"

    def params(self, settings):
        return date_params() + [
            Param("dimension", "string", "Segment dimension (omit for the total).",
                  enum=[k for k in SESSION_DIMENSIONS if k not in ("date", "week", "month")]),
            Param("compare_to", "string", "Comparison window.", default="previous_period",
                  enum=["previous_period", "previous_year"]),
            filters_param(),
        ]

    def template_vars(self, ctx, params):
        v = super().template_vars(ctx, params)
        s, e = params["start_date"], params["end_date"]
        if params["compare_to"] == "previous_year":
            ps, pe = s.replace(year=s.year - 1), e.replace(year=e.year - 1)
        else:
            length = (e - s).days + 1
            pe = s - dt.timedelta(days=1)
            ps = pe - dt.timedelta(days=length - 1)
        v.update(prev_start=ps, prev_end=pe)
        params["prev_start"], params["prev_end"] = ps, pe
        return v

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            return result
        metrics = ["traffic", "form_users", "form_submitters", "web_to_form_pct", "form_submit_rate",
                   "submit_rate", "sessions", "engagement_rate", "session_conversion_rate"]
        wide = df.pivot_table(index="segment", columns="period", values=metrics, aggfunc="first")
        wide.columns = [f"{m}_{p}" for m, p in wide.columns]
        wide = wide.reset_index()
        for m in metrics:
            cur, prev = wide.get(f"{m}_current"), wide.get(f"{m}_previous")
            if cur is None or prev is None:
                continue
            wide[f"{m}_change"] = cur - prev
            wide[f"{m}_change_pct"] = np.where(prev.fillna(0) != 0, (cur - prev) / prev, np.nan)
        if "form_submitters_change" in wide:
            total = wide["form_submitters_change"].sum()
            wide["share_of_submitter_change"] = wide["form_submitters_change"] / total if total else np.nan
            wide = wide.reindex(wide["form_submitters_change"].abs().sort_values(ascending=False).index)
        result.df = wide.reset_index(drop=True)
        result.params.update(prev_start=str(params["prev_start"]), prev_end=str(params["prev_end"]))
        return result
