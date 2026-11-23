"""Stage 4, final: the insights the chat service reads.

insights_table has one row per district, period, KPI and feature at two grains:
  week   one model week (Monday to Sunday)
  month  the 4 model weeks (28 days) ending on that week
with the KPI's actual and predicted count, the feature's value, its SHAP value (log1p scale; for a month, the mean over its
weeks weighted by predicted count) and its SHAP label: the KG driver or feature group it belongs to. The forecast week
(after the data) has no actual count. apply_driver_rules marks which driver contributions are surfaced (conf driver_rules). driver_links summarises SHAP into each driver's link to each KPI; publish copies the
KG tables the chat needs into the final layer.
"""
import numpy as np
import pandas as pd
import xgboost as xgb

MONTH_WEEKS = 4


def _month(x, weights=None):
    """Rolling 4-week sum (or mean weighted by weights) along the week axis (1); NaN until 4 weeks are available."""
    win = np.lib.stride_tricks.sliding_window_view
    pad = [(0, 0)] * x.ndim
    pad[1] = (MONTH_WEEKS - 1, 0)
    if weights is None:
        return np.pad(win(x, MONTH_WEEKS, axis=1).sum(-1), pad, constant_values=np.nan)
    num = win(x * weights, MONTH_WEEKS, axis=1).sum(-1)
    den = win(weights, MONTH_WEEKS, axis=1).sum(-1)
    return np.pad(num / np.where(den == 0, np.nan, den), pad, constant_values=np.nan)


def insights_table(model_scores, feature_map):
    s = model_scores.astype({"district": str, "kpi": str, "feature": str}).sort_values(["district", "week", "kpi", "feature"]).reset_index(drop=True)
    districts, weeks = sorted(s.district.unique()), np.sort(s.week.unique())
    kpis, feats = sorted(s.kpi.unique()), sorted(s.feature.unique())
    d, w, k, f = len(districts), len(weeks), len(kpis), len(feats)
    assert len(s) == d * w * k * f, "model scores must cover every district, week, KPI and feature"
    full = s.shap.to_numpy().reshape(d, w, k, f)
    actual = s.actual.to_numpy().reshape(d, w, k, f)[..., 0]
    pred = s.predicted.to_numpy().reshape(d, w, k, f)[..., 0]
    value = s.value.to_numpy().reshape(d, w, k, f)[:, :, 0, :]
    forecast = s.is_forecast.to_numpy().reshape(d, w, k, f)[:, :, 0, 0]
    grains = {
        "week": (actual, pred, value, full, 0),
        "month": (_month(actual), _month(pred), _month(value) / MONTH_WEEKS, _month(full, pred[..., None]), 7 * (MONTH_WEEKS - 1)),
    }
    label = feature_map.set_index("feature")
    out = []
    for grain, (a, p, v, sh, back) in grains.items():
        week = np.broadcast_to(weeks[None, :, None, None], (d, w, k, f))
        t = pd.DataFrame({
            "district": np.broadcast_to(np.array(districts)[:, None, None, None], (d, w, k, f)).reshape(-1),
            "grain": grain,
            "period_start": (week - np.timedelta64(back, "D")).reshape(-1),
            "period_end": (week + np.timedelta64(6, "D")).reshape(-1),
            "is_forecast": np.broadcast_to(forecast[:, :, None, None], (d, w, k, f)).reshape(-1),
            "kpi": np.broadcast_to(np.array(kpis)[None, None, :, None], (d, w, k, f)).reshape(-1),
            "actual": np.broadcast_to(a[..., None], (d, w, k, f)).reshape(-1),
            "predicted": np.broadcast_to(p[..., None], (d, w, k, f)).reshape(-1),
            "feature": np.broadcast_to(np.array(feats)[None, None, None, :], (d, w, k, f)).reshape(-1),
            "value": np.broadcast_to(v[:, :, None, :], (d, w, k, f)).reshape(-1),
            "shap": sh.reshape(-1),
        })
        out.append(t[t.predicted.notna()])
    out = pd.concat(out, ignore_index=True)
    out.insert(out.columns.get_loc("value"), "factor", out.feature.map(label.factor))
    out.insert(out.columns.get_loc("value"), "factor_type", out.feature.map(label.factor_type))
    for col in ("district", "grain", "kpi", "feature", "factor", "factor_type"):
        out[col] = out[col].astype("category")
    return out


def _direction(x, phi):
    """'+' when higher feature values push the prediction up, '-' when down, 'mixed' otherwise. High means above the median,
    or above the minimum when most weeks sit at the minimum (as with snow or holidays)."""
    ok = ~np.isnan(x)
    x, phi = x[ok], phi[ok]
    if len(x) < 10 or np.std(x) == 0:
        return "mixed"
    high = x > x.min() if (x == x.min()).mean() > 0.5 else x > np.median(x)
    if high.all() or not high.any():
        return "mixed"
    gap, size = phi[high].mean() - phi[~high].mean(), np.abs(phi).mean() + 1e-9
    return "+" if gap > 0.5 * size else "-" if gap < -0.5 * size else "mixed"


def driver_links(model_scores, feature_map, metrics):
    """Each driver's and group's link to each KPI over the known weeks: mean absolute SHAP (summed over its features), rank, and direction for drivers."""
    s = model_scores[~model_scores.is_forecast].sort_values(["kpi", "district", "week", "feature"])
    rows = []
    for kpi in metrics["kpis"]:
        k = s[s.kpi == kpi]
        shap = k.pivot_table(index=["district", "week"], columns="feature", values="shap", observed=True)
        value = k.pivot_table(index=["district", "week"], columns="feature", values="value", observed=True, dropna=False)
        for factor, g in feature_map.groupby("factor", sort=False):
            phi = shap[list(g.feature)].sum(axis=1).to_numpy()
            direction = None
            if g.factor_type.iat[0] == "driver":
                hit = g[g.kpi == kpi.removeprefix("tgt_")]
                own = (hit if len(hit) else g).feature.iat[0]
                direction = _direction(value[own].to_numpy(), shap[own].to_numpy())
            rows.append({"factor": factor, "factor_type": g.factor_type.iat[0], "kpi": kpi, "mean_abs_shap": float(np.abs(phi).mean()), "direction": direction})
    links = pd.DataFrame(rows)
    links["rank"] = links.groupby("kpi").mean_abs_shap.rank(ascending=False, method="first").astype(int)
    return links.sort_values(["kpi", "rank"]).reset_index(drop=True)


def insights_meta(model, features, feature_map, metrics, validation_summary, data_window, kg_tables):
    """The run's windows (data, site-level calls, model weeks, forecast week), base values and validation."""
    feats = list(feature_map.feature)
    end = pd.Timestamp(data_window["end"])
    known = features[~features.is_forecast]
    fw = features.week[features.is_forecast].iloc[0]
    base = model.get_booster().predict(xgb.DMatrix(features[feats].iloc[:1]), pred_contribs=True)[0, :, -1]
    return {
        "data_window": [data_window["start"], data_window["end"]],
        "site_calls_window": [str((end - pd.Timedelta(days=kg_tables["site_calls_days"] - 1)).date()), data_window["end"]],
        "trained_weeks": [str(known.week.min().date()), str(known.week.max().date())],
        "forecast_week": [str(fw.date()), str((fw + pd.Timedelta(days=6)).date())],
        "features": len(feats),
        "base_value_log1p": {k: float(base[j]) for j, k in enumerate(metrics["kpis"])},
        **validation_summary,
    }


def publish(*tables):
    """The KG tables the chat service reads, copied into the final layer unchanged."""
    return tables


def apply_driver_rules(insights, feature_map, driver_rules):
    """Mark each row surfaced or not, with the reason, by its factor's contribution in that district, period and KPI.
    Drivers and baselines are surfaced only if their push is at least min_effect_pct and their rule (if any) passes on the
    driver's value; prior trends and time of year are context and always kept."""
    key = ["district", "grain", "period_end", "kpi", "factor"]
    f = insights.groupby(key, observed=True).agg(shap=("shap", "sum"), value=("value", "first")).reset_index()
    role = feature_map.drop_duplicates("factor").set_index("factor").role
    f["role"] = f.factor.astype(str).map(role)
    push = np.expm1(f.shap.abs()) * 100
    contributing = push >= driver_rules["min_effect_pct"]
    passes = pd.Series(True, index=f.index)
    reason = pd.Series("contributing", index=f.index, dtype=object)
    for factor, rule in driver_rules["rules"].items():
        m = f.factor == factor
        v = f.value[m]
        if rule["when"] == "present":
            ok = v > 0
            reason[m] = np.where(ok, "present in the period", "not present in the period")
        elif rule["when"] == "matches_level":
            median = f[m].groupby(["grain", "period_end", "kpi"], observed=True).value.transform("median")
            ok = ((f.shap[m] > 0) & (v >= median)) | ((f.shap[m] < 0) & (v <= median))
            reason[m] = np.where(ok, "matches the district's level", "points against the district's level")
        elif rule["when"] == "unusual":
            ok = (v <= rule["low"]) | (v >= rule["high"])
            reason[m] = np.where(v <= rule["low"], "unusually low", np.where(v >= rule["high"], "unusually high", "typical value"))
        else:
            raise ValueError(f"unknown rule kind {rule['when']} for {factor}")
        direction = rule.get("direction")
        if direction is not None:
            if isinstance(direction, dict):
                up = v <= direction["up_until"]
            else:
                up = pd.Series(direction == "up", index=v.index)
            right_way = np.where(up, f.shap[m] > 0, f.shap[m] < 0)
            reason[m] = np.where(ok & ~right_way, "pushes against its logical direction", reason[m])
            ok = ok & right_way
        passes[m] = ok
    context = f.role.isin(["prior_trend", "season"])
    f["surfaced"] = context | (contributing & passes)
    f["surface_reason"] = np.where(context, "context", np.where(~contributing, "push under the minimum", reason))
    out = insights.merge(f[key + ["surfaced", "surface_reason"]], on=key, how="left")
    out["surface_reason"] = out.surface_reason.astype("category")
    return out
