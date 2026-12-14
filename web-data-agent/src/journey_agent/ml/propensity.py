"""Propensity models trained in Python (scikit-learn), not BigQuery ML.

Two targets share one pipeline:
  * conversion_propensity: will this user convert in the next N days?
  * return_likelihood:     will this user come back in the next N days?

Validation is out-of-time: train on an earlier cutoff, test on a later one,
so reported accuracy reflects how the model will be used. The final model is
refit on the latest cutoff and scores every user active in the feature window.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from ..analyses.base import _jsonable_params, Analysis, AnalysisResult, Param, register
from ..config import PROJECT_ROOT

CATEGORICAL = ["first_channel", "last_channel", "last_landing_group", "country", "device_category", "browser"]
DROP = ["user_pseudo_id", "label_converted", "label_returned", "label_form_submitted"]


def build_features(ctx, cutoff: dt.date, with_label: bool) -> pd.DataFrame:
    s = ctx.settings
    sql = ctx.renderer.render("ml/user_features.sql", cutoff=cutoff, with_label=with_label,
                              feature_days=s.get("ml.feature_window_days", 60),
                              label_days=s.get("ml.label_window_days", 30))
    df = ctx.runner.query(sql)
    for c in CATEGORICAL:
        if c in df:
            df[c] = df[c].astype("string").fillna("(not set)").astype(object)
    for c in df.columns:
        if c not in CATEGORICAL and c != "user_pseudo_id":
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


def make_pipeline(numeric: list[str], random_state: int) -> Pipeline:
    pre = ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=20, sparse_output=False),
         CATEGORICAL),
        ("num", "passthrough", numeric),
    ])
    clf = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31,
                                         l2_regularization=1.0, early_stopping=True,
                                         validation_fraction=0.15, random_state=random_state)
    return Pipeline([("pre", pre), ("clf", clf)])


def decile_table(y: np.ndarray, p: np.ndarray) -> pd.DataFrame:
    df = pd.DataFrame({"y": y, "p": p})
    df["decile"] = pd.qcut(df["p"].rank(method="first", ascending=False), 10, labels=list(range(1, 11)))
    t = df.groupby("decile", observed=True).agg(users=("y", "size"), positives=("y", "sum"),
                                                avg_score=("p", "mean")).reset_index()
    base = df["y"].mean()
    t["rate"] = t["positives"] / t["users"]
    t["lift"] = t["rate"] / base if base else np.nan
    t["cum_capture"] = t["positives"].cumsum() / max(df["y"].sum(), 1)
    return t


class _PropensityModel(Analysis):
    category = "Predictive models"
    label_col: str
    exclude_prior_converters: bool = False
    uses_window = False

    def params(self, settings):
        return [
            Param("as_of", "date", "Score users as of this date (defaults to latest data date + 1)."),
            Param("top_n", "integer", "Number of top-scored users to return.", default=50),
            Param("save", "boolean", "Save model, metrics and all scores under ml.output_dir "
                  "(and to BigQuery if ml.write_scores_to_bigquery).", default=True),
        ]

    def _prep(self, df: pd.DataFrame) -> pd.DataFrame:
        if self.exclude_prior_converters and "sessions_converted" in df:
            df = df[df["sessions_converted"] == 0]
        return df.reset_index(drop=True)

    def run(self, ctx, **raw):
        params = self.coerce(raw, ctx.settings)
        s = ctx.settings
        rs = int(s.get("ml.random_state", 42))
        label_days = int(s.get("ml.label_window_days", 30))
        latest = ctx.latest_date()
        score_cutoff = params.get("as_of") or latest + dt.timedelta(days=1)
        train_cutoff = latest - dt.timedelta(days=label_days - 1)          # newest cutoff with a full label window
        early_cutoff = train_cutoff - dt.timedelta(days=label_days)          # for out-of-time validation

        test_df = self._prep(build_features(ctx, train_cutoff, True))
        early_df = self._prep(build_features(ctx, early_cutoff, True))
        notes = []
        min_rows = int(s.get("ml.min_training_rows", 500))
        if len(test_df) < min_rows:
            raise ValueError(f"Only {len(test_df)} users in the feature window; need ml.min_training_rows={min_rows}.")

        numeric = [c for c in test_df.columns if c not in CATEGORICAL + DROP]
        if len(early_df) >= min_rows and early_df[self.label_col].nunique() == 2:
            train, test, validation = early_df, test_df, "out-of-time"
        else:
            train, test = train_test_split(test_df, test_size=0.3, random_state=rs,
                                           stratify=test_df[self.label_col])
            validation = "random 70/30 split (not enough history for out-of-time)"
            notes.append("Validation used a random split; accuracy may be optimistic.")
        if train[self.label_col].nunique() < 2:
            raise ValueError("Training data has only one class; widen the window or check the conversion events.")

        pipe = make_pipeline(numeric, rs)
        pipe.fit(train[CATEGORICAL + numeric], train[self.label_col].astype(int))
        y_test = test[self.label_col].astype(int).to_numpy()
        p_test = pipe.predict_proba(test[CATEGORICAL + numeric])[:, 1]
        metrics = {
            "validation": validation,
            "train_rows": int(len(train)), "test_rows": int(len(test)),
            "base_rate_test": float(y_test.mean()),
            "roc_auc": float(roc_auc_score(y_test, p_test)) if len(set(y_test)) == 2 else None,
            "pr_auc": float(average_precision_score(y_test, p_test)) if len(set(y_test)) == 2 else None,
            "brier": float(brier_score_loss(y_test, p_test)),
            "train_cutoff": str(early_cutoff if validation == "out-of-time" else train_cutoff),
            "test_cutoff": str(train_cutoff),
        }
        deciles = decile_table(y_test, p_test)
        sample = test.sample(min(len(test), 4000), random_state=rs)
        imp = permutation_importance(pipe, sample[CATEGORICAL + numeric], sample[self.label_col].astype(int),
                                     n_repeats=5, random_state=rs, scoring="roc_auc")
        importance = (pd.DataFrame({"feature": CATEGORICAL + numeric, "importance": imp.importances_mean,
                                    "std": imp.importances_std})
                      .sort_values("importance", ascending=False).head(15).reset_index(drop=True))
        # direction: how the positive rate differs between users above/below the median (numeric only)
        direction = []
        for f in importance["feature"]:
            if f in numeric:
                hi = test[test[f] > test[f].median()][self.label_col].mean()
                lo = test[test[f] <= test[f].median()][self.label_col].mean()
                direction.append("higher -> more likely" if hi > lo else "higher -> less likely")
            else:
                top = test.groupby(f)[self.label_col].mean().sort_values(ascending=False)
                direction.append(f"best: {top.index[0]}" if len(top) else "")
        importance["direction"] = direction

        # refit on the latest labelled cutoff (all rows) and score current users
        final = make_pipeline(numeric, rs)
        final.fit(test_df[CATEGORICAL + numeric], test_df[self.label_col].astype(int))
        cur = self._prep(build_features(ctx, score_cutoff, False))
        cur["score"] = final.predict_proba(cur[CATEGORICAL + numeric])[:, 1] if len(cur) else []
        cur["score_band"] = pd.qcut(cur["score"].rank(method="first"), 5,
                                    labels=["very low", "low", "medium", "high", "very high"]) if len(cur) >= 5 else "n/a"
        top = cur.sort_values("score", ascending=False).head(params["top_n"])
        cols = ["user_pseudo_id", "score", "score_band", "sessions", "recency_days", "last_channel", "country",
                "device_category", "sessions_service", "sessions_form_started"]
        top = top[[c for c in cols if c in top]]
        band = (cur.groupby("score_band", observed=True)
                .agg(users=("score", "size"), avg_score=("score", "mean")).reset_index()) if len(cur) else pd.DataFrame()

        if params["save"]:
            self._save(ctx, final, metrics, importance, cur)
        res = AnalysisResult(self.name, _jsonable_params(params), importance,
                             summary={**metrics, "scored_users": int(len(cur)), "score_as_of": str(score_cutoff)},
                             notes=notes,
                             extra={"decile_lift_on_test": deciles, "score_bands": band, "top_users": top})
        return res

    def _save(self, ctx, model, metrics, importance, scores):
        import joblib

        out = PROJECT_ROOT / ctx.settings.get("ml.output_dir", "reports/models") / self.name
        out.mkdir(parents=True, exist_ok=True)
        joblib.dump(model, out / "model.joblib")
        (out / "metrics.json").write_text(json.dumps(metrics, indent=2))
        importance.to_csv(out / "feature_importance.csv", index=False)
        scores[["user_pseudo_id", "score", "score_band"]].to_csv(out / "scores.csv", index=False)
        if ctx.settings.get("ml.write_scores_to_bigquery"):
            sc = scores[["user_pseudo_id", "score"]].copy()
            sc["score_band"] = scores["score_band"].astype(str)
            sc["scored_at"] = pd.Timestamp.utcnow()
            ctx.runner.write_dataframe(sc, f"user_scores_{self.name}")


@register
class ConversionPropensity(_PropensityModel):
    name = "conversion_propensity"
    description = (
        "Trains a gradient-boosted model (scikit-learn) predicting which users will convert (primary "
        "conversion) in the next ml.label_window_days, validated out-of-time. Returns AUC, decile lift, "
        "the behaviours that drive conversion, and the highest-propensity current users. Users who "
        "already converted are excluded.")
    label_col = "label_converted"
    exclude_prior_converters = True


@register
class ReturnLikelihood(_PropensityModel):
    name = "return_likelihood"
    description = (
        "Predicts which users will return to the site in the next ml.label_window_days (scikit-learn, "
        "out-of-time validation). Use it for remarketing audiences and churn-style questions.")
    label_col = "label_returned"
