"""Behavioural user segmentation (k-means on engagement and intent features)."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from ..analyses.base import Analysis, AnalysisResult, Param, register
from .propensity import build_features

SEG_FEATURES = ["sessions", "active_days", "avg_pageviews", "avg_engagement_sec", "engaged_share",
                "scroll_share", "recency_days", "sessions_service", "sessions_pricing", "sessions_form_page",
                "sessions_form_started", "sessions_converted", "site_searches", "n_channels", "paid_sessions"]

def name_segments(prof: pd.DataFrame) -> list[str]:
    """Readable heuristic names from each segment's profile vs the user-weighted average."""
    w = prof["users"] / prof["users"].sum()
    avg = {c: float((prof[c] * w).sum()) for c in prof.columns if c not in ("segment",) and
           pd.api.types.is_numeric_dtype(prof[c])}
    names = []
    for _, r in prof.iterrows():
        if r["converted_share"] >= max(0.2, 2 * avg["converted_share"]):
            n = "Converters"
        elif r["form_started_share"] >= max(0.3, 2 * avg["form_started_share"]):
            n = "Form starters, not yet converted"
        elif r["avg_engagement_sec"] < 10 and r["avg_pageviews"] <= 1.2:
            n = "Bounced visitors"
        elif r["sessions"] >= 1.8 * avg["sessions"] and r["sessions_service"] >= avg["sessions_service"]:
            n = "Returning service researchers"
        elif r["sessions_pricing"] >= 1.5 * avg["sessions_pricing"] and r["sessions_pricing"] > 0.2:
            n = "Price checkers"
        elif r["recency_days"] >= 1.5 * avg["recency_days"]:
            n = "Lapsed visitors"
        elif r["paid_sessions"] >= 1.5 * avg["paid_sessions"] and r["paid_sessions"] > 0.3:
            n = "Paid-driven visitors"
        elif r["avg_engagement_sec"] >= 1.3 * avg["avg_engagement_sec"]:
            n = "Engaged readers"
        else:
            n = "Casual browsers"
        while n in names:
            n = n + " (2)" if not n.endswith(")") else n[:-2] + str(int(n[-2]) + 1) + ")"
        names.append(n)
    return names


@register
class UserSegments(Analysis):
    name = "user_segments"
    category = "User behaviour"
    description = (
        "Clusters users active in the feature window into behavioural segments (k-means on log-scaled "
        "engagement and intent features, k chosen by silhouette). Returns each segment's size, profile, "
        "conversion rate and dominant channel/country/device, with an auto-generated name.")
    uses_window = False

    def params(self, settings):
        return [
            Param("k", "integer", "Number of segments (omit to pick 3-8 automatically)."),
            Param("as_of", "date", "Feature window ends the day before this date (default: latest + 1)."),
        ]

    def run(self, ctx, **raw):
        params = self.coerce(raw, ctx.settings)
        rs = int(ctx.settings.get("ml.random_state", 42))
        cutoff = params.get("as_of") or ctx.latest_date() + dt.timedelta(days=1)
        df = build_features(ctx, cutoff, with_label=False)
        if len(df) < 50:
            raise ValueError("Too few users for segmentation.")
        X = np.log1p(df[SEG_FEATURES].fillna(0).clip(lower=0))
        Xs = StandardScaler().fit_transform(X)
        if params.get("k"):
            k = int(params["k"])
        else:
            sample = np.random.default_rng(rs).choice(len(Xs), min(len(Xs), 5000), replace=False)
            scores = {}
            for kk in range(3, 9):
                lab = KMeans(kk, n_init=5, random_state=rs).fit_predict(Xs[sample])
                scores[kk] = silhouette_score(Xs[sample], lab)
            k = max(scores, key=scores.get)
        km = KMeans(k, n_init=10, random_state=rs).fit(Xs)
        df["segment"] = km.labels_
        prof = df.groupby("segment").agg(
            users=("user_pseudo_id", "size"),
            **{f: (f, "mean") for f in SEG_FEATURES},
            converted_share=("sessions_converted", lambda s: (s > 0).mean()),
            form_started_share=("sessions_form_started", lambda s: (s > 0).mean()),
        ).reset_index()
        for col in ("last_channel", "country", "device_category"):
            prof[f"top_{col}"] = df.groupby("segment")[col].agg(lambda s: s.value_counts().index[0]).values
        prof.insert(1, "segment_name", name_segments(prof))
        prof["share_of_users"] = prof["users"] / prof["users"].sum()
        prof = prof.sort_values("users", ascending=False).reset_index(drop=True)
        return AnalysisResult(self.name, {"k": k, "as_of": str(cutoff)}, prof,
                              summary={"k": k, "users": int(len(df))},
                              notes=["Segment names are heuristic labels from each segment's profile vs the average user; rename as needed."])
