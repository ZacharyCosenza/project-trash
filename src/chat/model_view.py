"""The model layer: looks up the nightly insights table (final layer) for a place.

Each factor has a role: driver (changes over time and pushes a period's prediction up or down), baseline (a constant trait of the
district that sets its level), prior_trend (the district's prior call trends) or season.

Periods are model weeks (Monday to Sunday) and months (the 4 model weeks ending on a week). A district is read directly;
a larger place combines its districts (counts summed, SHAP averaged weighted by predicted count); a section or sub-section
uses its district. SHAP values are on the log1p scale; effect_pct = exp(shap) - 1 is the approximate percent push on the
predicted count. Each driver's or group's SHAP is the sum over its model features.
"""
import numpy as np
import pandas as pd

from .graph import PARAMS, CATALOG, DRIVERS, FACTORS, FEATURE_MAP, G_links, GROUPS, LEVELS, NAME_OF, TYPE_OF, ancestor, under

META = CATALOG.load("final_meta")
FORECAST_END = pd.Timestamp(META["forecast_week"][1])
LAST_END = FORECAST_END - pd.Timedelta(days=7)
MODEL_INPUT = FEATURE_MAP.groupby("factor", sort=False).factor_definition.first().to_dict()
ROLE = FEATURE_MAP.groupby("factor", sort=False).role.first().to_dict()
CHANGING = [f for f, r in ROLE.items() if r in ("driver", "season")]
BASELINE = [f for f, r in ROLE.items() if r == "baseline"]
KIND = {"driver": "condition in the period", "baseline": "typical condition of the district", "season": "time of year"}
EXPLAINS = {**{d: spec.get("explains", "") for d, spec in DRIVERS.items()}, **{g: spec.get("explains", "") for g, spec in PARAMS["model_features"]["groups"].items()}}
MIN_PCT = PARAMS["driver_rules"]["min_effect_pct"]
DIRECTION = {f: r["direction"] for f, r in PARAMS["driver_rules"]["rules"].items() if r.get("direction") is not None}


def _goes_up(factor, value):
    """The way a directional driver may push: fixed, or by its value (snow: light raises, heavy lowers)."""
    d = DIRECTION[factor]
    return (value is not None and value <= d["up_until"]) if isinstance(d, dict) else d == "up"
READ = ("raising: what pushes calls up in this place and period; lowering: what pushes them down, most important first. effect_pct (for conditions in the period) is the size of the push against the typical level "
        "across districts and weeks; value against typical_district_value (the median district) shows the condition; explains says why it matters. Explain only with the list that matches the "
        "question: raising for high, worst, most or rising; lowering for low, best, least or falling. A typical condition of the district is why its level differs "
        "from elsewhere, never a change. Conditions in the period are shown only where the business rules surface them.")
KEY = ["grain", "kpi", "district", "period_end"]

_insights = CATALOG.load("final_insights")
kpis = _insights.drop_duplicates(KEY).set_index(KEY)[["period_start", "is_forecast", "actual", "predicted"]].sort_index()
shap = _insights.pivot_table(index=KEY, columns="factor", values="shap", aggfunc="sum", observed=True).sort_index()
surfaced = _insights.pivot_table(index=KEY, columns="factor", values="surfaced", aggfunc="first", observed=True).reindex(shap.index).astype(bool)
features = _insights.drop_duplicates(["grain", "district", "period_end", "feature"]).pivot_table(index=["grain", "district", "period_end"], columns="feature", values="value", observed=True).sort_index()
del _insights


def clean(x, digits=3):
    return None if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))) else round(float(x), digits)


def districts_of(place_id):
    """The districts whose model values make up a place, and a note when a smaller place uses its district's."""
    level = TYPE_OF[place_id]
    if level == "District":
        return [place_id], None
    if LEVELS.index(level) < LEVELS.index("District"):
        d = ancestor(place_id, "District")
        return [d], f"drivers are measured by district, so these are {NAME_OF[d]}'s"
    return under(place_id, "District"), None


def period_of(s, e):
    """The model period for a window: week for up to 7 days, else month; ending on the last model week with at least four days inside [s, e]."""
    grain = "week" if (e - s).days < 7 else "month"
    weeks = pd.date_range(e - pd.Timedelta(days=12), e, freq="W-MON")
    w = [x for x in weeks if (min(e, x + pd.Timedelta(days=6)) - max(s, x)).days + 1 >= 4]
    return grain, (w[-1] if w else weeks[0]) + pd.Timedelta(days=6)


def _rows(table, grain, kpi, districts, end):
    keys = [k for k in ((grain, kpi, d, end) for d in districts) if k in table.index]
    return table.loc[keys] if keys else None


def _counts(grain, kpi, districts, end, field):
    r = _rows(kpis, grain, kpi, districts, end)
    return np.nan if r is None else float(r[field].sum(min_count=1))


def _factor_shap(grain, kpi, districts, end, also=None):
    """Each factor's SHAP for the period, averaged across districts weighted by predicted count, counting a driver's contribution only in
    districts where the business rules surfaced it (in this period, or in the `also` period for a change)."""
    s, k = _rows(shap, grain, kpi, districts, end), _rows(kpis, grain, kpi, districts, end)
    if s is None:
        return None
    mask = _rows(surfaced, grain, kpi, districts, end).reindex(s.index).fillna(False).values
    if also is not None:
        other = _rows(surfaced, also[0], kpi, districts, also[1])
        if other is not None:
            mask = mask | other.droplevel(["grain", "period_end"]).reindex(s.index.droplevel(["grain", "period_end"])).fillna(False).values
    w = k.predicted.reindex(s.index).fillna(0).values
    w = w if w.sum() > 0 else np.ones(len(s))
    return pd.Series(np.average(s.values * mask, axis=0, weights=w), index=s.columns)


def _driver_value(driver, grain, kpi, districts, end, how="mean"):
    keys = [(grain, d, end) for d in districts if (grain, d, end) in features.index]
    rows = FEATURE_MAP[FEATURE_MAP.factor == driver]
    hit = rows[rows.kpi == kpi.removeprefix("tgt_")]
    col = (hit if len(hit) else rows).feature.iat[0]
    return float(getattr(features.loc[keys, col], how)()) if keys and col in features else np.nan


def _item(factor, effect, kpi, districts, period, before=None):
    item = {"factor": factor, "kind": KIND[ROLE[factor]], "effect_pct": clean(np.expm1(effect) * 100, 1)}
    if factor in DRIVERS:
        item["value"] = clean(_driver_value(factor, period[0], kpi, districts, period[1]))
        if before:
            item["value_before"] = clean(_driver_value(factor, before[0], kpi, districts, before[1]))
            if item["value"] is not None and item["value_before"] is not None and item["value"] != item["value_before"]:
                item["value_change"] = f"{'higher' if item['value'] > item['value_before'] else 'lower'} than before ({item['value']} against {item['value_before']})"
        else:
            item["typical_district_value"] = clean(_driver_value(factor, period[0], kpi, under("NYC", "District"), period[1], "median"))
    item["explains"] = EXPLAINS.get(factor, "")
    item["measured_as"] = MODEL_INPUT[factor]
    return item


def _material(factor, effect):
    """The time of year is always shown; a driver or typical condition only if its push reaches the business rules' minimum."""
    return ROLE[factor] == "season" or abs(np.expm1(effect) * 100) >= MIN_PCT


def _hide_size(items):
    """Typical conditions are named with their values only, in order of importance: no size, so they never read as adding calls."""
    return [{k: v for k, v in i.items() if not (k == "effect_pct" and i["kind"] == KIND["baseline"])} for i in items]


def _split(items, top=None):
    items = [i for i in items if i["effect_pct"]]
    raising = sorted((i for i in items if i["effect_pct"] > 0), key=lambda i: -i["effect_pct"])
    lowering = sorted((i for i in items if i["effect_pct"] < 0), key=lambda i: i["effect_pct"])
    return {"raising": _hide_size(raising[:top] if top else raising), "lowering": _hide_size(lowering[:top] if top else lowering)}


def change_rows(kpi, districts, now, before, top=None):
    """What raised and what lowered calls between two periods ((grain, period_end) each): drivers surfaced in either period, and the time of year.
    A driver with a logical direction (moving days, holidays, ASP days, snow) counts only when it is surfaced now and the change goes its way.
    Typical conditions of the district don't change, so they are left out."""
    s_now, s_then = _factor_shap(now[0], kpi, districts, now[1], also=before), _factor_shap(before[0], kpi, districts, before[1], also=now)
    s_present = _factor_shap(now[0], kpi, districts, now[1])
    if s_now is None or s_then is None:
        return {"raising": [], "lowering": []}
    items = []
    for f in CHANGING:
        delta = s_now[f] - s_then[f]
        if not _material(f, delta):
            continue
        if f in DIRECTION:
            value = _driver_value(f, now[0], kpi, districts, now[1])
            if s_present[f] == 0 or (delta > 0) != _goes_up(f, value):
                continue
        items.append(_item(f, delta, kpi, districts, now, before))
    return _split(items, top)


def level_rows(kpi, districts, now, top=None):
    """What raises and what lowers a place's calls in one period: surfaced drivers, the district's typical conditions, and the time of year."""
    s_now = _factor_shap(now[0], kpi, districts, now[1])
    if s_now is None:
        return {"raising": [], "lowering": []}
    items = [_item(f, s_now[f], kpi, districts, now) for f in CHANGING + BASELINE if _material(f, s_now[f])]
    return _split(items, top)


def _span(grain, end):
    return [str((end - pd.Timedelta(days=27 if grain == "month" else 6)).date()), str(end.date())]


def _no_model():
    return {"error": f"driver explanations cover weeks from {META['trained_weeks'][0]} to {META['forecast_week'][1]}"}


def forecast(place_id, kpi, view="change", top=6):
    """Next week's predicted count with last week's and the 4-week average count, and what moves it.
    view="change": against the place's last 4 weeks. view="level": pushes and baseline against the model's average."""
    districts, note = districts_of(place_id)
    nxt, last4 = ("week", FORECAST_END), ("month", LAST_END)
    out = {"place": {"id": place_id, "name": NAME_OF[place_id], "type": TYPE_OF[place_id]}, "kpi": kpi, "forecast_week": META["forecast_week"],
           "expected_count": clean(_counts("week", kpi, districts, FORECAST_END, "predicted"), 1),
           "last_week_count": clean(_counts("week", kpi, districts, LAST_END, "actual"), 0),
           "four_week_average_count": clean(_counts("month", kpi, districts, LAST_END, "actual") / 4, 1), "view": view}
    out.update(change_rows(kpi, districts, nxt, last4, top) if view == "change" else level_rows(kpi, districts, nxt, top))
    out["reading"] = READ + (" For view change, the pushes compare next week with the last 4 weeks." if view == "change" else "")
    out["forecast_accuracy"] = {"skill_vs_last_week_future_weeks": META["skill_vs_last_week"]["temporal"][kpi.removeprefix("tgt_")],
                               "nmae_future_weeks": META["validation_nmae"]["temporal"]["model"]}
    if note:
        out["note"] = note
    return out


def attribute(place_id, kpi, s, e, ps, pe, top=6):
    """The model's view of a past change: predicted counts for the window's model period against the previous one, and what moved the prediction."""
    districts, note = districts_of(place_id)
    now, before = period_of(s, e), period_of(ps, pe)
    if _rows(kpis, now[0], kpi, districts, now[1]) is None or _rows(kpis, before[0], kpi, districts, before[1]) is None:
        return _no_model()
    out = {"weeks": _span(*now), "previous_weeks": _span(*before), **change_rows(kpi, districts, now, before, top), "reading": READ + " The pushes compare these weeks with the weeks before."}
    if note:
        out["note"] = note
    return out


def level_view(place_id, kpi, s, e, top=6):
    """Why a place's predictions sit above or below the model's average over the window's model period: pushes and baseline."""
    districts, note = districts_of(place_id)
    now = period_of(s, e)
    if _rows(kpis, now[0], kpi, districts, now[1]) is None:
        return _no_model()
    out = {"weeks": _span(*now), **level_rows(kpi, districts, now, top), "reading": READ}
    if note:
        out["note"] = note
    return out


def _effect_text(factor, direction):
    if direction == "+":
        return f"more {factor} means more calls"
    if direction == "-":
        return f"more {factor} means fewer calls"
    return "varies with the period"


def links(kpi=None, driver=None):
    """The overall links across all weeks: mean absolute push per factor and KPI, with direction for drivers."""
    rows = []
    for f, k, a in G_links.edges(data=True):
        if (kpi and k != kpi) or (driver and f != driver) or ROLE[f] == "prior_trend":
            continue
        rows.append({"factor": f, "role": ROLE[f], "kpi": k, "rank_for_kpi": int(a["rank"]), "typical_size_pct": clean(np.expm1(a["mean_abs_shap"]) * 100, 1),
                     "direction": a["direction"], "effect": _effect_text(f, a["direction"]), "kind": KIND[ROLE[f]], "explains": EXPLAINS.get(f, ""), "measured_as": MODEL_INPUT[f]})
    return sorted(rows, key=lambda r: (r["kpi"], r["rank_for_kpi"]))


def model_period(period="month", end_date=None):
    """(grain, period_end) for a rolling week or month ending on end_date (default the data end), or next_week (the forecast week)."""
    if period == "next_week":
        return "week", FORECAST_END
    if period not in ("week", "month"):
        raise ValueError("period must be week, month or next_week")
    e = min(pd.Timestamp(end_date) if end_date else LAST_END, LAST_END)
    return period_of(e - pd.Timedelta(days=6 if period == "week" else 27), e)


def _period_label(grain, end):
    r = kpis.xs((grain, end), level=["grain", "period_end"]).iloc[0]
    return {"grain": grain, "start": str(pd.Timestamp(r.period_start).date()), "end": str(end.date()), "is_forecast": bool(r.is_forecast)}


def _effect_calls(shap_values, predicted):
    """Calls a driver adds to the prediction: the prediction minus the prediction without it (log1p model)."""
    return (np.asarray(predicted) + 1) * (1 - np.exp(-np.asarray(shap_values)))


def _link(factor, kpi):
    a = G_links.edges[factor, kpi]
    return {"direction": a["direction"], "mean_push_pct_all_weeks": clean(np.expm1(a["mean_abs_shap"]) * 100, 1)}


def drivers_for(place_id, kpi, period="month", end_date=None, top=8):
    """What raises a KPI in a place and period: the surfaced conditions in the period (with the calls they add) and the district's typical
    conditions that raise its level, each with its value, the citywide value and why it matters."""
    districts, note = districts_of(place_id)
    grain, end = model_period(period, end_date)
    s = _rows(shap, grain, kpi, districts, end)
    if s is None:
        return _no_model()
    k = _rows(kpis, grain, kpi, districts, end).reindex(s.index)
    weighted = _factor_shap(grain, kpi, districts, end)
    raising = []
    for f in [d for d in DRIVERS] + [g for g in BASELINE if g not in DRIVERS]:
        if weighted[f] <= 0 or not _material(f, weighted[f]):
            continue
        item = _item(f, weighted[f], kpi, districts, (grain, end))
        if ROLE[f] == "driver":
            item["effect_calls"] = clean(_effect_calls(s[f].values, k.predicted.values).sum(), 1)
        raising.append(item)
    raising.sort(key=lambda i: -i["effect_pct"])
    out = {"place": {"id": place_id, "name": NAME_OF[place_id], "type": TYPE_OF[place_id]}, "kpi": kpi, "period": _period_label(grain, end),
           "calls": clean(_counts(grain, kpi, districts, end, "actual"), 0), "raising": _hide_size(raising[:top]), "reading": READ}
    if note:
        out["note"] = note
    return out


def districts_for(driver, kpi=None, scope="NYC", period="month", end_date=None, top=10):
    """Districts most affected by a driver in a period. A changing driver: the calls it adds to each district's prediction (one KPI or all six).
    A baseline trait: how far it sets each district's baseline above average. Districts where it pushes down are left out."""
    grain, end = model_period(period, end_date)
    targets = [kpi] if kpi else list(G_links.successors(driver))
    baseline = ROLE[driver] == "baseline"
    rows = []
    for d in under(scope, "District") if TYPE_OF[scope] != "Site" else [ancestor(scope, "District")]:
        parts = []
        for k in targets:
            key = (grain, k, d, end)
            if key not in shap.index:
                continue
            phi = shap.loc[key, driver]
            if phi > 0 and surfaced.loc[key, driver]:
                parts.append({"kpi": k, "effect_pct": clean(np.expm1(phi) * 100, 1), **({} if baseline else {"effect_calls": clean(float(_effect_calls(phi, kpis.loc[key].predicted)), 1)})})
        if parts:
            key = "effect_pct" if baseline else "effect_calls"
            parts.sort(key=lambda p: -p[key])
            total = max(p["effect_pct"] for p in parts) if baseline else sum(p["effect_calls"] for p in parts)
            rows.append({"id": d, "name": NAME_OF[d], ("top_effect_pct" if baseline else "effect_calls"): clean(total, 1), "by_kpi": parts[:3],
                         "value": clean(_driver_value(driver, grain, targets[0], [d], end))})
    rows.sort(key=lambda r: -(r["top_effect_pct"] if baseline else r["effect_calls"]))
    reading = ("a typical condition of the district: top_effect_pct is how far it sets the district's level above the typical level for its most affected KPI; it is "
               "constant, so describe it as a typical condition of the district, not as adding calls or changing" if baseline else
               "effect_calls: calls the driver raised in the district in the period, against the typical level across all districts and weeks, summed over the KPIs "
               "it raises; effect_pct per KPI is the percent raise; districts are listed only where the business rules surface the driver")
    return {"driver": driver, "role": ROLE[driver], "kpi": kpi or "all", "scope": {"id": scope, "name": NAME_OF[scope], "type": TYPE_OF[scope]},
            "period": _period_label(grain, end), "districts_pushed_up": len(rows), "rows": rows[:top], "links": {k: _link(driver, k) for k in targets},
            "measured_as": MODEL_INPUT[driver], "reading": reading,
            **({"note": "no district had this driver raising calls in this period under the business rules (for example, no moving days, or typical weather)"} if not rows else {})}
