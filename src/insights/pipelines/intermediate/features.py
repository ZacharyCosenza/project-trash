"""Stage 2b, intermediate features: everything the block model needs to build a feature row for any block, week and call type.

The block x week x type grid is too large to store (tens of millions of rows), so block_inputs saves compact lookups: sorted
call keys (entity * W + week) per call type and entity (block, 150 m cell, district), permit keys, block traits, weekly city
weather and calendar counts, and district tonnage. materialize builds the float32 matrix for a list of rows with one function per
factor (FEATURE_BLOCKS), checked against feature_map. Weeks run Monday to Sunday from block_model.first_week; week t's features use
only data before t, except calendar days known in advance. A row's label is at least one call of its type on the block in the
horizon_weeks from t (block_from bbl only, as validated).

To add a factor: write its function, add it to FEATURE_BLOCKS and map its features in parameters_insights.yml (model_features).
"""
import numpy as np
import pandas as pd

from .blocks import LANDUSE, neighbour_offsets

OFFSETS = neighbour_offsets()


def _plain(kpi):
    return kpi.removeprefix("tgt_")


# ---------- map ----------
def feature_map(metrics, model_features):
    """One row per model feature: its driver or group, its role (driver, baseline, prior_trend, season, call_type), the KPI it belongs to
    (blank if shared), its template and definitions. Saved so training, scoring and the chat service read the same expansion."""
    kpis = [_plain(k) for k in metrics["kpis"]]
    defs = model_features["feature_definitions"]
    static = {d for d, spec in metrics["drivers"].items() if spec["time_grain"] == "static"}
    factors = [(d, "driver", "baseline" if d in static else "driver", t, defs[t[0]]) for d, t in model_features["drivers"].items()]
    factors += [(g, "group", v["role"], v["features"], v["description"]) for g, v in model_features["groups"].items()]
    rows = []
    for factor, kind, role, templates, factor_definition in factors:
        assert role in model_features["roles"], f"{factor} has an unknown role {role}"
        for t in templates:
            assert t in defs, f"feature {t} has no definition in model_features.feature_definitions"
            for k in (kpis if "{kpi}" in t else [""]):
                rows.append({"feature": t.format(kpi=k), "factor": factor, "factor_type": kind, "role": role, "kpi": k, "template": t,
                             "definition": defs[t], "factor_definition": factor_definition})
    out = pd.DataFrame(rows)
    assert out.feature.is_unique, f"features mapped twice: {sorted(out.feature[out.feature.duplicated()])}"
    return out


# ---------- inputs ----------
def block_inputs(kg_blocks, kg_calls, raw_permits, raw_weather, kg_calendar_days, kg_observations_monthly, metrics, block_model, data_window, blocks):
    """Compact lookups for building any feature row: call and permit keys, block arrays, weekly city drivers and district tonnage."""
    first = pd.Timestamp(block_model["first_week"])
    end = pd.Timestamp(data_window["end"])
    last_week = end - pd.Timedelta(days=end.dayofweek) - (pd.Timedelta(days=7) if end.dayofweek != 6 else pd.Timedelta(0))
    W = int((last_week - first).days // 7) + 1
    n = len(kg_blocks)
    district_ids = sorted(kg_blocks.district.unique())
    block_district = kg_blocks.district.map({d: i for i, d in enumerate(district_ids)}).values.astype(np.int64)
    cell = kg_blocks.cell.values.astype(np.int64)
    idx_of = kg_blocks.set_index("block_id").block_idx

    c = kg_calls[kg_calls.block_from == "bbl"]
    week = ((c.day - first).dt.days // 7).values
    ok = (week >= 0) & (week < W)
    calls = pd.DataFrame({"block": idx_of.reindex(c.block_id.values).values[ok].astype(np.int64), "week": week[ok], "kpi": c.kpi.values[ok]})
    ent = {"block": np.arange(n, dtype=np.int64), "cell": cell, "district": block_district}

    def keys(frame, entity):
        e = ent[entity][frame.block.values]
        good = e >= 0
        return np.sort(e[good] * W + frame.week.values[good])

    kpis = [_plain(k) for k in metrics["kpis"]]
    call_keys = {(s, e): keys(calls if s == "any" else calls[calls.kpi == f"tgt_{s}"], e) for s in ["any"] + kpis for e in ent}

    pm = raw_permits.assign(code=pd.to_numeric(raw_permits.bbl, errors="coerce") // 10000, day=pd.to_datetime(raw_permits.issued_date.str[:10], errors="coerce"))
    pm["block"] = pm.code.map(kg_blocks.set_index("block_code").block_idx)
    pm["week"] = (pm.day - first).dt.days // 7
    pm = pm.dropna(subset=["block", "week"])
    pm = pm[(pm.week >= 0) & (pm.week < W)].astype({"block": np.int64, "week": np.int64})
    permit_keys = {e: keys(pm, e) for e in ("block", "cell")}

    weeks = pd.DataFrame(raw_weather["daily"]).assign(day=lambda d: pd.to_datetime(d.time))
    weeks["week"] = (weeks.day - first).dt.days // 7
    wk = weeks.groupby("week").agg(temp=("temperature_2m_max", "mean"), rain=("precipitation_sum", "sum"), snow=("snowfall_sum", "sum"), wind=("wind_speed_10m_max", "mean"))
    pad = 8
    wk = wk.reindex(range(-pad, W + 1))

    cal = kg_calendar_days.assign(week=(kg_calendar_days.day - first).dt.days // 7)
    cw = cal.groupby("week")[["holiday", "asp", "moving"]].sum().reindex(range(0, W + 8)).fillna(0)

    tons = kg_observations_monthly[kg_observations_monthly.metric_id == "refuse_tons"]
    units = kg_blocks.groupby("district").residential_units.sum()
    tonnage = {(d, per): v / units[d] for d, per, v in zip(tons.place_id, tons.period, tons.value) if units.get(d, 0) > 0}

    traits = {c_: kg_blocks[c_].values.astype(np.float32) for c_ in kg_blocks.columns if c_.startswith("t_")}
    traits.update({c_: kg_blocks[c_].values.astype(np.float32) for c_ in ["lots", "residential_units"]})
    units_b = kg_blocks.residential_units.values.astype(float)
    traits["small_bldg_unit_share"] = np.where(units_b > 0, kg_blocks.small_bldg_units.values / np.where(units_b > 0, units_b, 1), np.nan).astype(np.float32)
    traits["vacant_industrial_lot_share"] = (kg_blocks.vacant_industrial_lots.values / kg_blocks.lots.values).astype(np.float32)
    traits["restaurants_block"] = kg_blocks.restaurant_count.values.astype(np.float32)
    traits["litter_baskets_block"] = kg_blocks.litter_basket_count.values.astype(np.float32)
    by_cell = pd.Series(traits["restaurants_block"]).groupby(cell).sum()
    around = sum(by_cell.reindex(cell + o).fillna(0).values for o in OFFSETS)
    traits["restaurants_nbhd"] = np.where(cell >= 0, around - traits["restaurants_block"], np.nan).astype(np.float32)
    frame = pd.DataFrame({"cell": cell, "units": kg_blocks.residential_units.values})
    traits["cell_blocks"] = np.where(cell >= 0, frame.groupby("cell").cell.transform("size"), np.nan).astype(np.float32)
    traits["cell_units"] = np.where(cell >= 0, frame.groupby("cell").units.transform("sum"), np.nan).astype(np.float32)

    return {"W": W, "first_week": str(first.date()), "last_week": str(last_week.date()), "n_blocks": n, "kpis": kpis, "cell": cell, "district": block_district,
            "district_ids": district_ids, "call_keys": call_keys, "permit_keys": permit_keys, "weather": {c_: wk[c_].values for c_ in wk.columns}, "weather_pad": pad,
            "calendar": {c_: cw[c_].values for c_ in cw.columns}, "tonnage": tonnage, "tonnage_lag_days": block_model["tonnage_publication_lag_days"],
            "traits": traits, "cap": blocks["weeks_since_cap"], "horizon": block_model["horizon_weeks"]}


# ---------- counters ----------
def count(keys, ent, lo, hi, W):
    """Keys of entity ent in weeks [lo, hi), for each row."""
    lo, hi = np.clip(lo, 0, W), np.clip(hi, 0, W)
    return (np.searchsorted(keys, ent * W + hi) - np.searchsorted(keys, ent * W + lo)).astype(np.float32)


def weeks_since(keys, ent, t, W, cap):
    i = np.searchsorted(keys, ent * W + t) - 1
    last = keys[np.clip(i, 0, len(keys) - 1)]
    return np.where((i >= 0) & (last // W == ent), t - last % W, cap).astype(np.float32)


def _history(inputs, block, t, s, prefix, other):
    """Calls of type s (other=True: every other type) on the block, in the rest of its cell, the rest of its 3x3 cells and its district."""
    W, K = inputs["W"], inputs["call_keys"]

    def c(entity, ent, lo, hi):
        v = count(K[("any", entity)], ent, lo, hi, W)
        return v - count(K[(s, entity)], ent, lo, hi, W) if other else count(K[(s, entity)], ent, lo, hi, W)

    out, own = {}, {}
    for w in (1, 4, 13, 52):
        own[w] = c("block", block, t - w, t)
        out[f"ft_{prefix}_block_{w}w"] = own[w]
    out[f"ft_{prefix}_block_weeks_since"] = weeks_since(K[("any" if other else s, "block")], block, t, W, inputs["cap"])
    cell = inputs["cell"][block]
    for w in (4, 13, 52):
        in_cell = c("cell", cell, t - w, t) - own[w]
        around = sum(c("cell", cell + o, t - w, t) for o in OFFSETS) - own[w]
        out[f"ft_{prefix}_cell_{w}w"] = np.where(cell >= 0, in_cell, np.nan).astype(np.float32)
        out[f"ft_{prefix}_nbhd_{w}w"] = np.where(cell >= 0, around, np.nan).astype(np.float32)
    out[f"ft_{prefix}_district_4w"] = c("district", inputs["district"][block], t - 4, t)
    return out


# ---------- one function per factor: (inputs, block, t, s) -> {feature: float32 array} ----------
def prior_trends(inputs, block, t, s):
    out = {**_history(inputs, block, t, s, "own", False), **_history(inputs, block, t, s, "other", True)}
    for x in inputs["kpis"]:
        for w in (13, 52):
            v = count(inputs["call_keys"][(x, "block")], block, t - w, t, inputs["W"])
            out[f"ft_x_{x}_block_{w}w"] = np.full_like(v, np.nan) if x == s else v
    return out


def call_type(inputs, block, t, s):
    return {f"ft_type_{x}": np.full(len(block), float(x == s), np.float32) for x in inputs["kpis"]}


def season(inputs, block, t, s):
    start = pd.Timestamp(inputs["first_week"]) + pd.to_timedelta(t * 7, unit="D")
    return {"ft_month": start.month.values.astype(np.float32), "ft_week_of_year": start.isocalendar().week.values.astype(np.float32)}


def block_size(inputs, block, t, s):
    tr = inputs["traits"]
    out = {"ft_lots": tr["lots"][block], "ft_unitsres": tr["residential_units"][block]}
    for c in ["unitstotal", "numbldgs", "lotarea", "bldgarea", "comarea", "resarea", "retailarea", "officearea", "max_floors", "median_year_built", "borough"]:
        out[f"ft_{c}"] = tr[f"t_{c}"][block]
    for name in LANDUSE.values():
        if name not in ("vacant", "industrial"):
            out[f"ft_share_{name}"] = tr[f"t_share_{name}"][block]
    out["ft_share_corner_lots"] = tr["t_share_corner_lots"][block]
    out["ft_cell_blocks"], out["ft_cell_units"] = tr["cell_blocks"][block], tr["cell_units"][block]
    return out


def _weather(inputs, col, t, weeks, how):
    v = inputs["weather"][col]
    rows = np.stack([v[inputs["weather_pad"] + t - d] for d in range(1, weeks + 1)])
    return (rows.mean(0) if how == "mean" else rows.sum(0)).astype(np.float32)


def temp_max(inputs, block, t, s):
    return {"ft_temp_1w": _weather(inputs, "temp", t, 1, "mean"), "ft_temp_4w": _weather(inputs, "temp", t, 4, "mean")}


def rain_mm(inputs, block, t, s):
    return {"ft_rain_1w": _weather(inputs, "rain", t, 1, "sum"), "ft_rain_4w": _weather(inputs, "rain", t, 4, "sum")}


def wind_max(inputs, block, t, s):
    return {"ft_wind_1w": _weather(inputs, "wind", t, 1, "mean"), "ft_wind_4w": _weather(inputs, "wind", t, 4, "mean")}


def snowfall_cm(inputs, block, t, s):
    return {"ft_snow_1w": _weather(inputs, "snow", t, 1, "sum"), "ft_snow_4w": _weather(inputs, "snow", t, 4, "sum")}


def _calendar(inputs, col, t, weeks):
    return sum(inputs["calendar"][col][t + d] for d in range(weeks)).astype(np.float32)


def collection_suspended(inputs, block, t, s):
    return {"ft_holiday_days_28d": _calendar(inputs, "holiday", t, 4), "ft_holiday_days_first_week": _calendar(inputs, "holiday", t, 1)}


def asp_suspended(inputs, block, t, s):
    return {"ft_asp_days_28d": _calendar(inputs, "asp", t, 4), "ft_asp_days_first_week": _calendar(inputs, "asp", t, 1)}


def moving_days(inputs, block, t, s):
    return {"ft_moving_days_28d": _calendar(inputs, "moving", t, 4), "ft_moving_days_first_week": _calendar(inputs, "moving", t, 1)}


def construction_permits(inputs, block, t, s):
    W, K = inputs["W"], inputs["permit_keys"]
    cell = inputs["cell"][block]
    on_block = count(K["block"], block, t - 13, t, W)
    around = np.where(cell >= 0, sum(count(K["cell"], cell + o, t - 13, t, W) for o in OFFSETS) - on_block, np.nan)
    return {"ft_permits_block_13w": np.log1p(on_block).astype(np.float32), "ft_permits_nbhd_13w": np.log1p(around).astype(np.float32)}


def refuse_tons(inputs, block, t, s):
    month = (pd.Timestamp(inputs["first_week"]) + pd.to_timedelta(t * 7 - inputs["tonnage_lag_days"], unit="D")).strftime("%Y-%m")
    ids = np.asarray(inputs["district_ids"])[inputs["district"][block]]
    return {"ft_refuse_tons_per_unit": np.array([inputs["tonnage"].get((d, m), np.nan) for d, m in zip(ids, month)], dtype=np.float32)}


def small_bldg_unit_share(inputs, block, t, s):
    return {"ft_small_bldg_unit_share": inputs["traits"]["small_bldg_unit_share"][block]}


def vacant_industrial_lot_share(inputs, block, t, s):
    return {"ft_vacant_industrial_lot_share": inputs["traits"]["vacant_industrial_lot_share"][block]}


def restaurants(inputs, block, t, s):
    return {"ft_restaurants_block": inputs["traits"]["restaurants_block"][block], "ft_restaurants_nbhd": inputs["traits"]["restaurants_nbhd"][block]}


def litter_baskets(inputs, block, t, s):
    return {"ft_litter_baskets_block": inputs["traits"]["litter_baskets_block"][block]}


FEATURE_BLOCKS = {
    "prior_trends": prior_trends, "call_type": call_type, "season": season, "block_size": block_size,
    "temp_max": temp_max, "rain_mm": rain_mm, "wind_max": wind_max, "snowfall_cm": snowfall_cm,
    "collection_suspended": collection_suspended, "asp_suspended": asp_suspended, "moving_days": moving_days,
    "construction_permits": construction_permits, "refuse_tons": refuse_tons,
    "small_bldg_unit_share": small_bldg_unit_share, "vacant_industrial_lot_share": vacant_industrial_lot_share,
    "restaurants": restaurants, "litter_baskets": litter_baskets,
}


def check_blocks(feature_map):
    """Refuse a factor with no function or a function for an unmapped factor."""
    factors = set(feature_map.factor)
    assert factors == set(FEATURE_BLOCKS), f"factors without a function: {sorted(factors - set(FEATURE_BLOCKS))}; functions without a factor: {sorted(set(FEATURE_BLOCKS) - factors)}"


def materialize(inputs, feature_map, block, week, kpi):
    """The float32 feature matrix (columns in feature_map order) for rows (block index, week index, plain KPI name). Each factor's
    function must return exactly its mapped features."""
    names = list(feature_map.feature)
    col = {n: i for i, n in enumerate(names)}
    expected = feature_map.groupby("factor").feature.apply(set).to_dict()
    X = np.empty((len(block), len(names)), np.float32)
    for s in inputs["kpis"]:
        m = np.flatnonzero(kpi == s)
        if len(m) == 0:
            continue
        b, t = block[m].astype(np.int64), week[m].astype(np.int64)
        for factor, fn in FEATURE_BLOCKS.items():
            cols = fn(inputs, b, t, s)
            assert set(cols) == expected[factor], f"{factor}: function returns {sorted(set(cols) ^ expected[factor])} differently from feature_map"
            for n, v in cols.items():
                X[m, col[n]] = v
    return X


def labels(inputs, block, week, kpi):
    """1 if the block gets at least one call of the row's type in the horizon from its week; NaN where the horizon passes the data."""
    y = np.zeros(len(block), np.float32)
    for s in inputs["kpis"]:
        m = np.flatnonzero(kpi == s)
        if len(m):
            y[m] = count(inputs["call_keys"][(s, "block")], block[m].astype(np.int64), week[m], week[m] + inputs["horizon"], inputs["W"]) > 0
    return np.where(week + inputs["horizon"] <= inputs["W"], y, np.nan).astype(np.float32)


def calls_in(inputs, block, week, kpi):
    """Calls of the row's type on the block in the horizon from its week (NaN past the data)."""
    v = np.zeros(len(block), np.float32)
    for s in inputs["kpis"]:
        m = np.flatnonzero(kpi == s)
        if len(m):
            v[m] = count(inputs["call_keys"][(s, "block")], block[m].astype(np.int64), week[m], week[m] + inputs["horizon"], inputs["W"])
    return np.where(week + inputs["horizon"] <= inputs["W"], v, np.nan).astype(np.float32)
