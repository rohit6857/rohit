"""Small statistics helpers used to keep the agent honest about noise."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats as st


def wilson_ci(successes, trials, z: float = 1.96):
    s = np.asarray(successes, dtype=float)
    n = np.asarray(trials, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        p = s / n
        denom = 1 + z**2 / n
        centre = (p + z**2 / (2 * n)) / denom
        half = z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
    return centre - half, centre + half


def two_prop_z(s1, n1, s2, n2):
    """z and two-sided p for p1 vs p2 (arrays broadcast)."""
    s1, n1, s2, n2 = (np.asarray(x, dtype=float) for x in (s1, n1, s2, n2))
    with np.errstate(invalid="ignore", divide="ignore"):
        p1, p2 = s1 / n1, s2 / n2
        p = (s1 + s2) / (n1 + n2)
        se = np.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
        z = (p1 - p2) / se
    pval = 2 * (1 - st.norm.cdf(np.abs(z)))
    return z, pval


def bh_adjust(pvals) -> np.ndarray:
    """Benjamini-Hochberg FDR adjustment (NaNs kept as NaN)."""
    p = np.asarray(pvals, dtype=float)
    out = np.full_like(p, np.nan)
    mask = ~np.isnan(p)
    if not mask.any():
        return out
    pv = p[mask]
    order = np.argsort(pv)
    ranked = pv[order] * len(pv) / (np.arange(len(pv)) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    adj = np.empty_like(pv)
    adj[order] = np.clip(ranked, 0, 1)
    out[mask] = adj
    return out


def flag_vs_rest(df: pd.DataFrame, success_col: str, trial_col: str, min_trials: int,
                 prefix: str, alpha: float = 0.05) -> pd.DataFrame:
    """Compare each row's rate with all other rows combined.

    Adds <prefix>_ci_low/high, <prefix>_vs_rest (above / below / same / low volume).
    """
    out = df.copy()
    s, n = out[success_col].astype(float), out[trial_col].astype(float)
    lo, hi = wilson_ci(s, n)
    out[f"{prefix}_ci_low"], out[f"{prefix}_ci_high"] = lo, hi
    _, p = two_prop_z(s, n, s.sum() - s, n.sum() - n)
    q = bh_adjust(p)
    rate, rest = s / n, (s.sum() - s) / (n.sum() - n)
    flag = np.where(n < min_trials, "low volume",
                    np.where(q < alpha, np.where(rate > rest, "above", "below"), "same"))
    out[f"{prefix}_vs_rest"] = flag
    return out
