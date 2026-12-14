"""Funnel analysis with configurable, strictly ordered steps."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..stats import wilson_ci
from .base import Analysis, Param, date_params, register

SESSION_BREAKDOWNS = ["channel", "country", "device_category", "browser", "landing_page_group",
                      "user_type", "source_medium", "campaign", "week", "month"]
USER_BREAKDOWNS = ["channel", "country", "device_category", "landing_page_group"]


@register
class Funnel(Analysis):
    name = "funnel"
    category = "Funnels"
    description = (
        "Ordered funnel from config (funnels:), per session or per user. Returns units reaching each "
        "step, step-to-step conversion, drop-off, overall conversion and the biggest leak, optionally "
        "split by a dimension (e.g. channel, device_category, country) to see where each segment leaks.")
    template = "analyses/funnel.sql"

    def params(self, settings):
        return date_params() + [
            Param("funnel_name", "string", "Configured funnel.", required=True,
                  enum=lambda s: [f["name"] for f in s.funnels]),
            Param("breakdown", "string", "Optional split. User-scope funnels accept channel (first touch), "
                  "country, device_category, landing_page_group.", enum=SESSION_BREAKDOWNS),
            Param("max_hours", "integer", "Optional cap on hours from first to last step (user funnels)."),
        ]

    def template_vars(self, ctx, params):
        v = super().template_vars(ctx, params)
        f = ctx.settings.funnel(params["funnel_name"])
        scope = f.get("scope", "session")
        if scope == "user" and params.get("breakdown") and params["breakdown"] not in USER_BREAKDOWNS:
            raise ValueError(f"User funnels support breakdowns {USER_BREAKDOWNS}")
        v.update(steps=f["steps"], scope=scope, breakdown=params.get("breakdown"))
        return v

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            result.notes.append("No units entered the first step.")
            return result
        df = df.sort_values(["segment", "step_number"]).reset_index(drop=True)
        first = df.groupby("segment")["units"].transform("first")
        prev = df.groupby("segment")["units"].shift(1)
        df["step_conversion"] = np.where(prev.isna(), 1.0, df["units"] / prev)
        df["drop_off"] = np.where(prev.isna(), 0, prev - df["units"])
        df["overall_conversion"] = df["units"] / first
        lo, hi = wilson_ci(df["units"], first)
        df["overall_ci_low"], df["overall_ci_high"] = lo, hi
        result.df = df
        leaks = df[df["step_number"] > 1].sort_values("step_conversion").groupby("segment").head(1)
        result.summary = {
            "biggest_leak_by_segment": {r.segment: f"{r.step_name} ({r.step_conversion:.1%} of previous step)"
                                        for r in leaks.itertuples()},
        }
        return result
