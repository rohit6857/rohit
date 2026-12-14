"""Multi-touch attribution in Python: rule-based models and a first-order
Markov chain (removal effect), on cross-session channel paths."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from ..analyses.base import Analysis, AnalysisResult, Param, date_params, register

START, CONV, NULL = "(start)", "(conversion)", "(null)"


def _split(path: str) -> list[str]:
    return [p.strip() for p in str(path).split(">") if p.strip()]


def rule_based(paths: pd.DataFrame) -> pd.DataFrame:
    credit = defaultdict(lambda: defaultdict(float))
    for row in paths[paths["conversions"] > 0].itertuples():
        steps = _split(row.channel_path)
        if not steps:
            continue
        n, c = len(steps), float(row.conversions)
        credit["first_touch"][steps[0]] += c
        credit["last_touch"][steps[-1]] += c
        for i, ch in enumerate(steps):
            credit["linear"][ch] += c / n
            if n == 1:
                pos = 1.0
            elif n == 2:
                pos = 0.5
            else:
                pos = 0.4 if i in (0, n - 1) else 0.2 / (n - 2)
            credit["position_based"][ch] += c * pos
            # time decay by position: each earlier step gets half the weight of the next one
            w = 0.5 ** (n - 1 - i)
            credit["time_decay"][ch] += c * w / sum(0.5 ** (n - 1 - j) for j in range(n))
    return pd.DataFrame(credit).fillna(0.0)


def markov(paths: pd.DataFrame) -> tuple[pd.Series, float]:
    """Removal-effect attribution with a first-order Markov chain."""
    trans = defaultdict(lambda: defaultdict(float))
    for row in paths.itertuples():
        steps = [START] + _split(row.channel_path)
        conv, users = float(row.conversions), float(row.users)
        for a, b in zip(steps[:-1], steps[1:]):
            trans[a][b] += users
        trans[steps[-1]][CONV] += conv
        trans[steps[-1]][NULL] += users - conv
    states = sorted({s for s in trans} | {t for d in trans.values() for t in d} - {CONV, NULL})
    channels = [s for s in states if s != START]

    def conv_prob(removed: str | None) -> float:
        tr = [s for s in states if s != removed]
        idx = {s: i for i, s in enumerate(tr)}
        n = len(tr)
        Q = np.zeros((n, n))
        R = np.zeros(n)
        for a in tr:
            tot = sum(trans[a].values())
            if tot == 0:
                continue
            for b, v in trans[a].items():
                if b == CONV:
                    R[idx[a]] += v / tot
                elif b == NULL or b == removed:
                    continue  # removed channel behaves like a dead end
                else:
                    Q[idx[a], idx[b]] += v / tot
        x = np.linalg.solve(np.eye(n) - Q, R)
        return float(x[idx[START]])

    base = conv_prob(None)
    effects = pd.Series({c: 1 - conv_prob(c) / base if base else 0.0 for c in channels})
    total_conv = float(paths["conversions"].sum())
    share = effects / effects.sum() if effects.sum() else effects
    return share * total_conv, base


@register
class Attribution(Analysis):
    name = "attribution"
    category = "Attribution"
    description = (
        "Credits conversions to channels across the full journey (first touch, last touch, linear, "
        "position-based, time-decay and data-driven Markov removal effect), computed in Python on "
        "user channel paths. Shows which channels start, assist and close journeys.")
    template = "ml/attribution_paths.sql"

    def params(self, settings):
        return date_params() + [Param("max_path_length", "integer",
                                      "Keep the last N touches of long paths.", default=12)]

    def postprocess(self, ctx, params, result):
        paths = result.df.copy()
        if paths.empty or paths["conversions"].sum() == 0:
            result.notes.append("No conversions in the window.")
            return result
        m = int(params["max_path_length"])
        paths["channel_path"] = paths["channel_path"].map(lambda p: " > ".join(_split(p)[-m:]))
        paths = paths.groupby("channel_path", as_index=False)[["users", "conversions", "conversion_value"]].sum()
        rb = rule_based(paths)
        mk, base = markov(paths)
        table = rb.join(mk.rename("markov"), how="outer").fillna(0.0)
        total = table["last_touch"].sum()
        for c in list(table.columns):
            table[f"{c}_share"] = table[c] / total if total else np.nan
        table["markov_vs_last_touch"] = (table["markov"] - table["last_touch"]) / table["last_touch"].replace(0, np.nan)
        table["role"] = np.select(
            [table["first_touch"] > table["last_touch"] * 1.2, table["last_touch"] > table["first_touch"] * 1.2],
            ["opener", "closer"], "balanced")
        table = table.reset_index().rename(columns={"index": "channel"}).sort_values("markov", ascending=False)
        result.df = table.reset_index(drop=True)
        result.summary = {"conversions": float(paths["conversions"].sum()), "users": float(paths["users"].sum()),
                          "journey_conversion_probability": base,
                          "multi_touch_share_of_conversions": float(
                              paths.loc[paths["channel_path"].str.contains(">"), "conversions"].sum()
                              / paths["conversions"].sum())}
        result.extra["top_converting_paths"] = (paths.sort_values("conversions", ascending=False).head(20)
                                                .reset_index(drop=True))
        return result
