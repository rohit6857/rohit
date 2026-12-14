"""Cross-session journeys and user behaviour."""
from __future__ import annotations

import pandas as pd

from .base import Analysis, Param, date_params, filters_param, register


@register
class TimeToConvert(Analysis):
    name = "time_to_convert"
    category = "Journeys & paths"
    description = ("How long and how many sessions users need from first visit to first conversion, "
                   "by first-touch channel or country. Shapes retargeting windows and lead nurture timing.")
    template = "analyses/time_to_convert.sql"

    def params(self, settings):
        return date_params() + [Param("by", "string", "Segment.", default="first_channel",
                                      enum=["first_channel", "country", "all"])]


@register
class ChannelPaths(Analysis):
    name = "channel_paths"
    category = "Journeys & paths"
    description = ("Most common cross-session channel journeys (e.g. 'Organic Search > Direct > Paid Search') "
                   "up to the first conversion, with conversion rate per journey.")
    template = "analyses/channel_paths.sql"

    def params(self, settings):
        return date_params() + [
            Param("converters_only", "boolean", "Only users who converted.", default=False),
            Param("min_users", "integer", "Minimum users per path.", default=10),
            Param("limit", "integer", "Max rows.", default=40),
        ]


@register
class CohortRetention(Analysis):
    name = "cohort_retention"
    category = "User behaviour"
    description = "First-visit cohorts (weekly or monthly) and the share of each cohort that comes back N periods later."
    template = "analyses/cohort_retention.sql"

    def params(self, settings):
        return date_params() + [Param("grain", "string", "Cohort grain.", default="week", enum=["week", "month"])]

    def postprocess(self, ctx, params, result):
        df = result.df
        if df.empty:
            return result
        size = df[df["periods_since_first"] == 0].set_index("cohort")["active_users"]
        df["cohort_size"] = df["cohort"].map(size)
        df["retention"] = df["active_users"] / df["cohort_size"]
        matrix = df.pivot_table(index="cohort", columns="periods_since_first", values="retention").reset_index()
        matrix.columns = [str(c) for c in matrix.columns]
        result.extra["retention_matrix"] = matrix
        return result


@register
class EngagementDepth(Analysis):
    name = "engagement_depth"
    category = "User behaviour"
    description = "Form KPIs by session depth (page views) and engaged time buckets: how much engagement precedes a submit."
    template = "analyses/engagement_depth.sql"

    def params(self, settings):
        return date_params() + [filters_param()]


@register
class UserFrequency(Analysis):
    name = "user_frequency"
    category = "User behaviour"
    description = "Users by visit frequency and recency band with conversion rate: loyalty and re-engagement sizing."
    template = "analyses/user_frequency.sql"


@register
class EventBreakdown(Analysis):
    name = "event_breakdown"
    category = "User behaviour"
    description = ("Counts, users and sessions for any GA4 events (scroll, click, file_download, video_*, custom "
                   "events), optionally by a session dimension. Use it to explore what is tracked.")
    template = "analyses/event_breakdown.sql"

    def params(self, settings):
        return date_params() + [
            Param("event_names", "array", "Only these event names (omit for all)."),
            Param("breakdown", "string", "Optional session dimension.",
                  enum=["channel", "country", "device_category", "browser", "landing_page_group", "user_type"]),
            Param("limit", "integer", "Max rows.", default=100),
        ]
