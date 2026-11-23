"""Stage 2b, intermediate features: model features on a district x week spine.

feature_spine holds every district and week (Monday to Sunday, the model's grain only) from the history start to the week
after the data, with the six targets (tgt_). Each block node adds one KG driver's or feature group's ft_ columns to that
spine; assemble_features joins the blocks and checks them against feature_map. To add a driver: write its block function,
add it to FEATURE_BLOCKS and map its features in conf/base/parameters_model_features.yml.

Every feature for week t uses data from before t, except calendar items known in advance (holidays, ASP days, moving days,
month, week of year). 2024 counts are read only as lag history.
"""
import numpy as np
import pandas as pd

KEY = ["district", "week"]


def _monday(days):
    return days - pd.to_timedelta(days.dt.dayofweek, unit="D")


def _plain(kpi):
    return kpi.removeprefix("tgt_")


def _frame(spine):
    return pd.DataFrame(index=pd.MultiIndex.from_frame(spine[KEY]))


def _district_static(kg_places):
    """District components of the static drivers (residential units, lots, restaurants, baskets, area), one row per district."""
    return kg_places[kg_places.type == "District"].set_index("place_id")


def _weekly_district(spine, kg_observations_daily, metric):
    """A daily district metric summed by district and week, on the spine (0 where nothing was recorded)."""
    o = kg_observations_daily[kg_observations_daily.metric_id == metric]
    o = o.assign(district=o.place_id, week=_monday(pd.to_datetime(o.period)))
    return o.groupby(KEY).value.sum().reindex(_frame(spine).index).fillna(0)


def _last4(s):
    return s.groupby(level="district").transform(lambda x: x.shift(1).rolling(4).sum())


def _weather_last_week(spine, kg_observations_daily, metric, how, column):
    o = kg_observations_daily[(kg_observations_daily.place_id == "NYC") & (kg_observations_daily.metric_id == metric)]
    o = o.assign(week=_monday(pd.to_datetime(o.period)))
    agg = np.mean if how == "mean" else np.sum
    weeks = pd.DatetimeIndex(sorted(spine.week.unique()))
    weekly = o.groupby("week").value.apply(lambda s: agg(s.values)).reindex(weeks).shift(1)
    f = _frame(spine)
    f[column] = weekly.reindex(f.index.get_level_values("week")).values
    return f.reset_index()


def _calendar_count(spine, kg_calendar_days, flag, column):
    cal = kg_calendar_days.groupby(_monday(kg_calendar_days.day))[flag].sum()
    f = _frame(spine)
    f[column] = cal.reindex(f.index.get_level_values("week")).values
    return f.reset_index()


def _trait(spine, kg_places, column, fn):
    st = _district_static(kg_places)
    f = _frame(spine)
    f[column] = fn(st).reindex(f.index.get_level_values("district")).values
    return f.reset_index()


# ---------- map and spine ----------
def feature_map(metrics, model_features):
    """One row per model feature: its KG driver or group, its role (driver, baseline, prior_trend, season), the KPI it belongs to (blank if shared), its template and definitions.
    Saved so training, insights and the chat service read the same expansion."""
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


def feature_spine(calls, history, kg_places, kg_observations_daily, metrics, features, places):
    """Every district and week from the history start to the forecast week, with target counts (unknown for the forecast week)."""
    kpi_of = {ct: kpi for kpi, spec in metrics["kpis"].items() for ct in spec["complaint_types"]}
    boroughs = {b["board"]: bid for bid, b in places["boroughs"].items()}
    districts = sorted(kg_places.place_id[kg_places.type == "District"])
    data_end = pd.to_datetime(kg_observations_daily.period[kg_observations_daily.metric_id.isin(list(metrics["kpis"]))]).max()
    last_week = data_end + pd.Timedelta(days=1)
    last_week = last_week - pd.Timedelta(days=last_week.dayofweek + 7)
    forecast_week = last_week + pd.Timedelta(days=7)

    old = history.assign(day=pd.to_datetime(history.day.str[:10]), n=history.n.astype(int))
    new = calls[["created_date", "complaint_type", "community_board"]].reset_index(drop=True)
    new = new.assign(day=pd.to_datetime(new.created_date.str[:10]), n=1)
    c = pd.concat([old[["community_board", "complaint_type", "day", "n"]], new[new.day <= data_end][["community_board", "complaint_type", "day", "n"]]])

    def district_of_board(board):
        num, _, boro = str(board).partition(" ")
        return f"{boroughs[boro]}{int(num):02d}" if boro in boroughs and num.isdigit() else None

    c["district"], c["kpi"] = c.community_board.map(district_of_board), c.complaint_type.map(kpi_of)
    c = c.dropna(subset=["district", "kpi"])
    c = c[c.district.isin(districts)]
    c["week"] = _monday(c.day)
    weeks = pd.date_range(features["history_start"], forecast_week, freq="W-MON")
    index = pd.MultiIndex.from_product([districts, weeks], names=KEY)
    y = c.groupby(["district", "week", "kpi"]).n.sum().unstack("kpi").reindex(index)[list(metrics["kpis"])]
    known = y.index.get_level_values("week") <= last_week
    y[known] = y[known].fillna(0)
    out = y.reset_index()
    out.columns.name = None
    out["is_forecast"] = out.week == forecast_week
    out["in_model"] = out.week >= pd.Timestamp(features["first_week"])
    return out


# ---------- blocks: one per KG driver or feature group ----------
def prior_trends(feature_spine, kg_observations_daily, metrics):
    """Prior call trends for every call type: last week, the 4- and 13-week means, the same 3 weeks a year earlier (log counts),
    and the share of the previous 4 weeks' calls at repeat locations."""
    f = _frame(feature_spine)
    for kid in metrics["kpis"]:
        k, logy = _plain(kid), np.log1p(feature_spine.set_index(KEY)[kid])
        g = logy.groupby(level="district")
        num = _last4(_weekly_district(feature_spine, kg_observations_daily, f"repeat_calls_{kid}"))
        den = _last4(_weekly_district(feature_spine, kg_observations_daily, kid))
        f[f"ft_{k}_repeat_share_4w"] = (num / den.replace(0, np.nan)).values
        f[f"ft_{k}_last_week"] = g.shift(1)
        f[f"ft_{k}_mean_4w"] = g.transform(lambda x: x.shift(1).rolling(4).mean())
        f[f"ft_{k}_mean_13w"] = g.transform(lambda x: x.shift(1).rolling(13).mean())
        f[f"ft_{k}_year_ago_3w"] = g.transform(lambda x: x.shift(51).rolling(3).mean())
    return f.reset_index()


def season(feature_spine):
    f = _frame(feature_spine)
    wk = f.index.get_level_values("week")
    f["ft_month"], f["ft_week_of_year"] = wk.month, wk.isocalendar().week.values.astype(int)
    return f.reset_index()


def district_size(feature_spine, kg_places):
    a = _trait(feature_spine, kg_places, "ft_log_residential_units", lambda st: np.log(st.residential_units))
    b = _trait(feature_spine, kg_places, "ft_units_per_km2", lambda st: st.residential_units / st.area_km2)
    return a.assign(ft_units_per_km2=b.ft_units_per_km2.values)


def snowfall_cm(feature_spine, kg_observations_daily):
    return _weather_last_week(feature_spine, kg_observations_daily, "snowfall_cm", "sum", "ft_snowfall_last_week")


def rain_mm(feature_spine, kg_observations_daily):
    return _weather_last_week(feature_spine, kg_observations_daily, "rain_mm", "sum", "ft_rain_last_week")


def temp_max(feature_spine, kg_observations_daily):
    return _weather_last_week(feature_spine, kg_observations_daily, "temp_max", "mean", "ft_temp_max_last_week")


def wind_max(feature_spine, kg_observations_daily):
    return _weather_last_week(feature_spine, kg_observations_daily, "wind_max", "mean", "ft_wind_max_last_week")


def collection_suspended(feature_spine, kg_calendar_days):
    return _calendar_count(feature_spine, kg_calendar_days, "holiday", "ft_holiday_days")


def asp_suspended(feature_spine, kg_calendar_days):
    return _calendar_count(feature_spine, kg_calendar_days, "asp", "ft_asp_days")


def moving_days(feature_spine, kg_calendar_days):
    return _calendar_count(feature_spine, kg_calendar_days, "moving", "ft_moving_days")


def small_bldg_unit_share(feature_spine, kg_places):
    return _trait(feature_spine, kg_places, "ft_small_bldg_unit_share", lambda st: st.small_bldg_units / st.residential_units)


def restaurants(feature_spine, kg_places):
    return _trait(feature_spine, kg_places, "ft_restaurants_per_1k_units", lambda st: st.restaurant_count / st.residential_units * 1000)


def litter_baskets(feature_spine, kg_places):
    return _trait(feature_spine, kg_places, "ft_litter_baskets_per_km2", lambda st: st.litter_basket_count / st.area_km2)


def vacant_industrial_lot_share(feature_spine, kg_places):
    return _trait(feature_spine, kg_places, "ft_vacant_industrial_lot_share", lambda st: st.vacant_industrial_lots / st.lots)


def refuse_tons(feature_spine, kg_places, kg_observations_monthly, features):
    """Refuse tons per residential unit in the month published about six weeks before the week."""
    st = _district_static(kg_places)
    tons = kg_observations_monthly[kg_observations_monthly.metric_id == "refuse_tons"].set_index(["place_id", "period"]).value
    f = _frame(feature_spine)
    wk, dist = f.index.get_level_values("week"), f.index.get_level_values("district")
    published = (wk - pd.Timedelta(days=features["tonnage_publication_lag_days"])).strftime("%Y-%m")
    f["ft_refuse_tons_per_unit"] = [tons.get((d, m), np.nan) for d, m in zip(dist, published)] / st.residential_units.reindex(dist).values
    return f.reset_index()


def construction_permits(feature_spine, kg_observations_daily):
    f = _frame(feature_spine)
    f["ft_permits_4w"] = np.log1p(_last4(_weekly_district(feature_spine, kg_observations_daily, "construction_permits")).values)
    return f.reset_index()


SPINE, PLACES, DAILY, CAL = "int_spine", "int_places", "int_observations_daily", "int_calendar_days"
FEATURE_BLOCKS = {
    "prior_trends": (prior_trends, [SPINE, DAILY, "params:metrics"]),
    "season": (season, [SPINE]),
    "district_size": (district_size, [SPINE, PLACES]),
    "snowfall_cm": (snowfall_cm, [SPINE, DAILY]),
    "rain_mm": (rain_mm, [SPINE, DAILY]),
    "temp_max": (temp_max, [SPINE, DAILY]),
    "wind_max": (wind_max, [SPINE, DAILY]),
    "collection_suspended": (collection_suspended, [SPINE, CAL]),
    "asp_suspended": (asp_suspended, [SPINE, CAL]),
    "moving_days": (moving_days, [SPINE, CAL]),
    "small_bldg_unit_share": (small_bldg_unit_share, [SPINE, PLACES]),
    "restaurants": (restaurants, [SPINE, PLACES]),
    "litter_baskets": (litter_baskets, [SPINE, PLACES]),
    "vacant_industrial_lot_share": (vacant_industrial_lot_share, [SPINE, PLACES]),
    "refuse_tons": (refuse_tons, [SPINE, PLACES, "int_observations_monthly", "params:features"]),
    "construction_permits": (construction_permits, [SPINE, DAILY]),
}


def assemble_features(feature_spine, feature_map, *blocks):
    """Join the blocks onto the spine and keep the model rows: district, week, targets, features (in feature_map order), is_forecast.
    Refuses blocks that don't match feature_map: a factor with no block, a block for an unmapped factor, or a column mapped elsewhere."""
    factor_of = feature_map.set_index("feature").factor
    built = {}
    for block in blocks:
        cols = [c for c in block.columns if c not in KEY]
        owners = set(factor_of.reindex(cols).fillna("<unmapped>"))
        assert len(owners) == 1 and "<unmapped>" not in owners, f"block columns {cols} don't belong to one mapped factor: {owners}"
        factor = owners.pop()
        assert factor not in built, f"two blocks for {factor}"
        expected = list(feature_map.feature[feature_map.factor == factor])
        assert sorted(cols) == sorted(expected), f"{factor}: block has {sorted(cols)}, feature_map expects {sorted(expected)}"
        built[factor] = block.set_index(KEY)
    missing = sorted(set(feature_map.factor) - set(built))
    assert not missing, f"factors in conf with no feature block: {missing}"
    spine = feature_spine.set_index(KEY)
    targets = [c for c in spine.columns if c.startswith("tgt_")]
    out = pd.concat([spine[targets], *built.values()], axis=1)
    out = out[list(targets) + list(feature_map.feature)].assign(is_forecast=spine.is_forecast)
    return out[spine.in_model.values].reset_index()
