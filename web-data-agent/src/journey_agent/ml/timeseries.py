"""Forecasting and anomaly detection on daily KPIs (statsmodels)."""
from __future__ import annotations

import datetime as dt
import warnings

import numpy as np
import pandas as pd

from ..analyses.base import _jsonable_params, SESSION_DIMENSIONS, Analysis, AnalysisResult, Param, date_params, filters_param, register

COUNT_METRICS = ["traffic", "form_users", "form_submitters", "sessions", "engaged_sessions", "converting_sessions"]
RATE_METRICS = {"web_to_form_pct": ("form_users", "traffic"), "form_submit_rate": ("form_submitters", "form_users"),
                "submit_rate": ("form_submitters", "traffic"), "engagement_rate": ("engaged_sessions", "sessions"),
                "session_conversion_rate": ("converting_sessions", "sessions")}
SEGMENT_DIMS = [k for k in SESSION_DIMENSIONS if k not in ("date", "week", "month", "day_of_week", "hour_of_day")]


def daily_series(ctx, params, segment_dim=None) -> pd.DataFrame:
    sql = ctx.renderer.render("ml/daily_metrics.sql", dims=SESSION_DIMENSIONS, segment_dim=segment_dim,
                              start_date=params["start_date"], end_date=params["end_date"],
                              filters=params.get("filters") or {})
    df = ctx.runner.query(sql)
    df["date"] = pd.to_datetime(df["date"])
    return df


def _complete(s: pd.Series, start, end) -> pd.Series:
    idx = pd.date_range(start, end, freq="D")
    return s.reindex(idx, fill_value=0.0).astype(float)


def _fit_ets(y: pd.Series):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    seasonal = "add" if len(y) >= 21 else None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal=seasonal,
                                    seasonal_periods=7 if seasonal else None,
                                    initialization_method="estimated").fit()


def _smape(a, f):
    a, f = np.asarray(a, float), np.asarray(f, float)
    d = np.abs(a) + np.abs(f)
    return float(np.mean(np.where(d == 0, 0, 2 * np.abs(a - f) / d)))


@register
class Forecast(Analysis):
    name = "forecast"
    category = "Predictive models"
    description = (
        "Forecasts a daily KPI (traffic, form users, form submitters, sessions, conversions) for the next "
        "N days with Holt-Winters exponential smoothing (weekly seasonality, damped trend), with 80% and "
        "95% intervals and a backtest against a seasonal-naive baseline. Optionally for one channel or "
        "country via filters.")

    def params(self, settings):
        return date_params() + [
            Param("metric", "string", "Daily count metric.", default="form_submitters", enum=COUNT_METRICS),
            Param("horizon_days", "integer", "Days ahead.", default=28),
            filters_param(),
        ]

    def run(self, ctx, **raw):
        params = self.coerce(raw, ctx.settings)
        if not raw.get("start_date"):
            params["start_date"] = None
        end = params.get("end_date") or ctx.latest_date()
        params["end_date"] = end
        params["start_date"] = params["start_date"] or end - dt.timedelta(days=364)
        df = daily_series(ctx, params)
        y = _complete(df.groupby("date")[params["metric"]].sum(), params["start_date"], end)
        if (y > 0).any():
            y = y.loc[y.ne(0).idxmax():]  # drop days before tracking started
        h = int(params["horizon_days"])
        if len(y) < 28:
            raise ValueError("Need at least 28 days of history to forecast.")
        # backtest on the last h days (or 25% of history)
        hb = min(h, max(7, len(y) // 4))
        train, hold = y.iloc[:-hb], y.iloc[-hb:]
        fb = _fit_ets(train).forecast(hb)
        naive = np.resize(train.iloc[-7:].to_numpy(), hb)
        back = {"backtest_days": hb, "smape_model": _smape(hold, fb), "smape_seasonal_naive": _smape(hold, naive)}
        fit = _fit_ets(y)
        fc = fit.forecast(h)
        sims = fit.simulate(h, repetitions=500, error="add", anchor="end")
        q = np.nanpercentile(np.asarray(sims), [2.5, 10, 90, 97.5], axis=1)
        out = pd.DataFrame({"date": fc.index.date, "forecast": np.clip(fc.to_numpy(), 0, None),
                            "lo95": np.clip(q[0], 0, None), "lo80": np.clip(q[1], 0, None),
                            "hi80": q[2], "hi95": q[3]})
        recent = y.iloc[-h:].sum() if len(y) >= h else y.sum()
        summary = {**back, "metric": params["metric"], "forecast_total": float(out["forecast"].sum()),
                   "last_period_actual_total": float(recent),
                   "expected_change_pct": float(out["forecast"].sum() / recent - 1) if recent else None}
        notes = []
        if back["smape_model"] > back["smape_seasonal_naive"]:
            notes.append("Model did not beat the seasonal-naive baseline in backtest; treat as directional.")
        hist = pd.DataFrame({"date": y.index.date[-56:], "actual": y.to_numpy()[-56:]})
        return AnalysisResult(self.name, _jsonable_params(params), out, summary=summary,
                              notes=notes, extra={"recent_history": hist})


@register
class Anomalies(Analysis):
    name = "anomalies"
    category = "Monitoring"
    description = (
        "Detects unusual days in a KPI (counts or rates such as submit_rate) using STL decomposition "
        "(weekly seasonality) and a robust z-score on the residual, overall or for each value of a "
        "segment dimension (e.g. channel, country). Good for 'did anything break or spike?'.")

    def params(self, settings):
        return date_params() + [
            Param("metric", "string", "Metric to monitor.", default="form_submitters",
                  enum=COUNT_METRICS + list(RATE_METRICS)),
            Param("segment_dimension", "string", "Check each value of this dimension separately.", enum=SEGMENT_DIMS),
            Param("top_segments", "integer", "Only the largest N segments.", default=8),
            Param("threshold", "number", "Robust z-score threshold.", default=3.5),
            Param("min_daily_base", "integer", "Rates are only checked on days whose denominator "
                  "is at least this (and segments whose median day reaches it).", default=30),
            filters_param(),
        ]

    def run(self, ctx, **raw):
        from statsmodels.tsa.seasonal import STL

        params = self.coerce(raw, ctx.settings)
        ctx.window(params)
        df = daily_series(ctx, params, params.get("segment_dimension"))
        metric = params["metric"]
        segs = (df.groupby("segment")["traffic"].sum().sort_values(ascending=False)
                .head(params["top_segments"]).index.tolist())
        rows = []
        for seg in segs:
            d = df[df["segment"] == seg].groupby("date").sum(numeric_only=True)
            if metric in RATE_METRICS:
                num, den = RATE_METRICS[metric]
                n = _complete(d[num], params["start_date"], params["end_date"])
                dd = _complete(d[den], params["start_date"], params["end_date"])
                y = (n / dd.replace(0, np.nan)).interpolate().bfill().ffill()
                base = dd
            else:
                y = _complete(d[metric], params["start_date"], params["end_date"])
                base = y
            min_base = params["min_daily_base"] if metric in RATE_METRICS else 5
            if len(y) < 21 or y.std() == 0 or base.median() < min_base:
                continue
            res = STL(y, period=7, robust=True).fit()
            r = res.resid
            # robust scale with a floor, so near-constant series do not explode the z-score
            scale = max(np.median(np.abs(r - np.median(r))) * 1.4826, r.std(), 1e-9)
            z = (r - np.median(r)) / scale
            flagged = z.index[(np.abs(z) > params["threshold"]) & (base >= min_base)]
            for date in flagged:
                rows.append({"segment": seg, "date": date.date(), "value": float(y[date]),
                             "expected": float(res.trend[date] + res.seasonal[date]),
                             "robust_z": float(z[date]), "direction": "spike" if z[date] > 0 else "drop",
                             "base_volume": float(base[date])})
        out = pd.DataFrame(rows)
        if not out.empty:
            out = out.sort_values(["date", "robust_z"], ascending=[False, False]).reset_index(drop=True)
        return AnalysisResult(self.name, _jsonable_params(params), out,
                              summary={"segments_considered": len(segs), "anomalies": int(len(out))},
                              notes=["Segments too small for the min_daily_base are skipped."])
