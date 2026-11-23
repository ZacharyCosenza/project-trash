"""Stage 3, model: fit the weekly multi-output XGBoost model, validate it three ways against two naive baselines, and draw SHAP beeswarms."""
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
import xgboost as xgb
from sklearn.model_selection import KFold



def _columns(metrics, feature_map):
    """Plain KPI names, target columns (tgt_) and feature columns (ft_, in feature_map order)."""
    targets = list(metrics["kpis"])
    return [t.removeprefix("tgt_") for t in targets], targets, list(feature_map.feature)


def _known(features):
    return features[~features.is_forecast].reset_index(drop=True)


def _fit(X, Y, xgb_params):
    return xgb.XGBRegressor(**xgb_params).fit(X, np.log1p(Y))


def _predict(model, X):
    return np.clip(np.expm1(model.predict(X)), 0, None)


def _folds(panel, scheme, params):
    week, district = panel.week, panel.district
    if scheme == "random":
        return list(KFold(params["random_folds"], shuffle=True, random_state=params["seed"]).split(np.arange(len(panel))))
    if scheme == "temporal":
        blocks = np.array_split(np.sort(week.unique())[-params["temporal_weeks"]:], params["temporal_blocks"])
        return [(np.where(week < b[0])[0], np.where(week.isin(b))[0]) for b in blocks]
    names = np.array(sorted(district.unique()))
    np.random.RandomState(params["seed"]).shuffle(names)
    return [(np.where(~district.isin(g))[0], np.where(district.isin(g))[0]) for g in np.array_split(names, params["district_folds"])]


def _precision_at_5(week, y, pred):
    out = []
    for j in range(y.shape[1]):
        df = pd.DataFrame({"week": week, "y": y[:, j], "p": pred[:, j]}).reset_index(drop=True)
        out.append(np.mean([len(set(g.nlargest(5, "y").index) & set(g.nlargest(5, "p").index)) / 5 for _, g in df.groupby("week")]))
    return out


def train_model(features, metrics, feature_map, xgb_params):
    _, targets, feats = _columns(metrics, feature_map)
    panel = _known(features)
    return _fit(panel[feats], panel[targets].values, xgb_params)


def cross_validate(features, metrics, feature_map, xgb_params, validation):
    """One row per scheme, fold and predictor (model, naive last week, naive 4-week mean): normalised MAE, MAE per KPI and, for future weeks, precision at 5."""
    kpis, targets, feats = _columns(metrics, feature_map)
    panel = _known(features)
    y = panel[targets].values
    means = y.mean(0)
    naive = {"naive_last_week": "last_week", "naive_four_week_mean": "mean_4w"}
    rows = []
    for scheme in validation["schemes"]:
        for i, (tr, te) in enumerate(_folds(panel, scheme, validation)):
            preds = {"model": _predict(_fit(panel[feats].iloc[tr], y[tr], xgb_params), panel[feats].iloc[te])}
            for name, suffix in naive.items():
                preds[name] = np.expm1(panel[[f"ft_{k}_{suffix}" for k in kpis]].values[te])
            for name, pred in preds.items():
                mae = np.abs(pred - y[te]).mean(0)
                row = {"scheme": scheme, "fold": i, "predictor": name, "nmae": float((mae / means).mean()), **{f"mae_{k}": float(v) for k, v in zip(kpis, mae)}}
                if scheme == "temporal":
                    row.update({f"precision_at_5_{k}": v for k, v in zip(kpis, _precision_at_5(panel.week.values[te], y[te], pred))})
                rows.append(row)
    return pd.DataFrame(rows)


def summarise_validation(scores, metrics, validation):
    kpis = [t.removeprefix("tgt_") for t in metrics["kpis"]]
    mean = scores.groupby(["scheme", "predictor"]).mean(numeric_only=True)
    skill = {s: {k: round(float(1 - mean.loc[(s, "model"), f"mae_{k}"] / mean.loc[(s, "naive_last_week"), f"mae_{k}"]), 3) for k in kpis} for s in validation["schemes"]}
    return {
        "validation_nmae": {s: {p: round(float(mean.loc[(s, p), "nmae"]), 4) for p in ("model", "naive_four_week_mean", "naive_last_week")} for s in validation["schemes"]},
        "skill_vs_last_week": skill,
        "precision_at_5_future_weeks": {p: {k: round(float(mean.loc[("temporal", p), f"precision_at_5_{k}"]), 3) for k in kpis} for p in ("model", "naive_last_week")},
        "schemes": validation["schemes"],
    }


def plot_validation(summary):
    v = summary["validation_nmae"]
    schemes, predictors = list(v), ["model", "naive_four_week_mean", "naive_last_week"]
    fig, ax = plt.subplots(figsize=(8, 4.5))
    x = np.arange(len(schemes))
    for i, p in enumerate(predictors):
        ax.bar(x + (i - 1) * 0.27, [v[s][p] for s in schemes], 0.27, label=p.replace("_", " "))
    ax.set_xticks(x)
    ax.set_xticklabels(schemes)
    ax.set_ylabel("normalised MAE (lower is better)")
    ax.set_title("Weekly district model against naive baselines")
    ax.legend()
    fig.tight_layout()
    return fig


def shap_plots(model, features, metrics, feature_map):
    """One SHAP beeswarm per KPI over all known district-weeks: {shap_<kpi>.png: figure}."""
    kpis, _, feats = _columns(metrics, feature_map)
    X = _known(features)[feats]
    contrib = model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)
    out = {}
    for j, k in enumerate(kpis):
        exp = shap.Explanation(values=contrib[:, j, :-1], base_values=contrib[:, j, -1], data=X.values, feature_names=feats)
        plt.figure()
        shap.plots.beeswarm(exp, max_display=15, show=False)
        fig = plt.gcf()
        fig.suptitle(f"{k.replace('_', ' ')}: SHAP values (log1p scale)")
        fig.tight_layout()
        out[f"shap_{k}.png"] = fig
    return out


def score(model, features, metrics, feature_map):
    """Predictions and SHAP for every district-week, the forecast week included: one row per district, week, KPI and feature,
    with the KPI's actual and predicted count and the feature's value and SHAP (log1p scale)."""
    kpis, feats = list(metrics["kpis"]), list(feature_map.feature)
    panel = features.sort_values(["district", "week"]).reset_index(drop=True)
    contrib = model.get_booster().predict(xgb.DMatrix(panel[feats]), pred_contribs=True)
    pred = np.clip(np.expm1(model.predict(panel[feats])), 0, None)
    n, k, f = len(panel), len(kpis), len(feats)
    out = pd.DataFrame({
        "district": np.repeat(panel.district.values, k * f),
        "week": np.repeat(panel.week.values, k * f),
        "is_forecast": np.repeat(panel.is_forecast.values, k * f),
        "kpi": np.tile(np.repeat(kpis, f), n),
        "actual": np.repeat(panel[kpis].values.reshape(-1), f),
        "predicted": np.repeat(pred.reshape(-1), f),
        "feature": np.tile(feats, n * k),
        "value": np.broadcast_to(panel[feats].values[:, None, :], (n, k, f)).reshape(-1),
        "shap": contrib[:, :, :-1].reshape(-1),
    })
    for col in ("district", "kpi", "feature"):
        out[col] = out[col].astype("category")
    return out
