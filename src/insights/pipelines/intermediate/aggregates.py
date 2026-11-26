"""Stage 2a, intermediate aggregates: the KG tables, built from the raw pulls.

Places are City -> Borough -> District -> Block (blocks.py) -> Site. A 311 request belongs to the district of its community board,
to the block of its lot (bbl; a request without one gets the block of the nearest lot, for display only) and to a site: its
address, or its rounded location when there is no address. District components are the sums of their blocks. Observations are
long format (metric_id, place_id, period, value) at district or city level; block counts are a separate block-day table.
"""
import io
import json

import geopandas as gpd
import numpy as np
import pandas as pd
from dateutil.easter import easter

from .blocks import nearest_block

WEEKDAYS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
COMPONENTS = ["residential_units", "small_bldg_units", "lots", "vacant_industrial_lots", "restaurant_count", "litter_basket_count", "area_km2"]


def _window(data_window):
    return pd.Timestamp(data_window["start"]), pd.Timestamp(data_window["end"])


def _district_id(cd, places):
    num_to_id = {b["number"]: bid for bid, b in places["boroughs"].items()}
    return f"{num_to_id[int(cd) // 100]}{int(cd) % 100:02d}"


# ---------- calendar ----------
def _nth_weekday(year, month, weekday, nth, after_day=0):
    days = pd.date_range(f"{year}-{month:02d}-01", periods=pd.Period(f"{year}-{month:02d}").days_in_month)
    days = days[(days.dayofweek == WEEKDAYS[weekday]) & (days.day > after_day)]
    return days[nth - 1] if nth > 0 else days[nth]


def _expand_days(rules, years):
    """{date: name} for one rule set (fixed, observed, nth_weekday, easter, dated) over the years."""
    out = {}
    for y in years:
        for md, name in rules.get("fixed", {}).items():
            d = pd.Timestamp(f"{y}-{md}")
            out[d] = name
            if md in rules.get("observed", []) and d.dayofweek in (5, 6):
                out[d + pd.Timedelta(days=-1 if d.dayofweek == 5 else 1)] = f"{name} (observed)"
        for r in rules.get("nth_weekday", []):
            out[_nth_weekday(y, r["month"], r["weekday"], r["nth"], r.get("after_day", 0))] = r["name"]
        for r in rules.get("easter", []):
            out[pd.Timestamp(easter(y)) + pd.Timedelta(days=r["days_from_easter"])] = r["name"]
    for d, name in rules.get("dated", {}).items():
        if pd.Timestamp(d).year in years:
            d = pd.Timestamp(d)
            out[d] = f"{out[d]} / {name}" if d in out and name not in out[d] else name
    return dict(sorted(out.items()))


def calendar_days(calendar, data_window, kg_tables):
    """One row per day from the window start to calendar_horizon_days past its end: holiday (DSNY no collection), asp (ASP suspended
    on a weekday that isn't a DSNY holiday), moving (month turnover days), with names. Read by the KG tables and the model features."""
    start, end = _window(data_window)
    days = pd.date_range(start, end + pd.Timedelta(days=kg_tables["calendar_horizon_days"]))
    years = range(days[0].year, days[-1].year + 1)
    holidays = _expand_days(calendar["dsny_no_collection_holidays"], years)
    asp = _expand_days(calendar["asp_suspension_days"], years)
    m = calendar["moving_days"]
    d = pd.DataFrame({"day": days})
    d["holiday"] = days.isin(list(holidays)).astype(float)
    d["asp"] = (days.isin(list(asp)) & (d.holiday.values == 0) & (days.dayofweek < 5)).astype(float)
    d["moving"] = (((days.days_in_month - days.day) < m["last_days_of_month"]) | (days.day <= m["first_days_of_month"])).astype(float)
    d["holiday_name"] = [holidays.get(x, "") for x in days]
    d["asp_name"] = [asp.get(x, "") for x in days]
    return d


# ---------- places ----------
def districts(raw_districts, places):
    """The 59 community districts (joint interest areas such as parks and airports left out), with land area."""
    d = gpd.read_file(io.BytesIO(raw_districts.encode())).to_crs(4326)
    d["cd"] = d.boro_cd.astype(int)
    d = d[d.cd % 100 <= 18].copy()
    d["district_id"] = d.cd.map(lambda cd: _district_id(cd, places))
    d["area_km2"] = d.to_crs(2263).area * 0.09290304 / 1e6
    return d.sort_values("cd").reset_index(drop=True)


def _round(coords):
    return [_round(c) for c in coords] if isinstance(coords[0], list) else [round(coords[0], 4), round(coords[1], 4)]


def district_shapes(districts, kg_tables):
    """The 59 district outlines for the chat's maps: simplified GeoJSON with each district's place_id, coordinates to 4 decimals."""
    d = districts[["district_id", "geometry"]].rename(columns={"district_id": "place_id"})
    d["geometry"] = d.geometry.simplify(kg_tables["district_shape_simplify_deg"], preserve_topology=True)
    shapes = json.loads(d.to_json(drop_id=True))
    for f in shapes["features"]:
        f["geometry"]["coordinates"] = _round(f["geometry"]["coordinates"])
    return json.dumps(shapes, separators=(",", ":"))


def place_table(districts, kg_blocks, places):
    """City, boroughs and districts with names and aliases; districts also carry the components of the static drivers, summed over their blocks."""
    rows = [{"place_id": "NYC", "type": "City", "name": "New York City", "parent_id": "", "aliases": "nyc|citywide|city"}]
    for b, spec in places["boroughs"].items():
        rows.append({"place_id": b, "type": "Borough", "name": spec["name"], "parent_id": "NYC", "aliases": spec["name"].lower()})
    for r in districts.itertuples():
        did, cd = r.district_id, r.cd
        boro = places["boroughs"][did[:2]]["name"]
        hood = places["neighbourhoods"][str(cd)]
        aliases = {did.lower(), f"{did[:2]} {cd % 100}".lower(), f"{did[:2]}{cd % 100}".lower(), f"{boro} {cd % 100}".lower(), f"{boro} cb{cd % 100}".lower(),
                   f"{boro} community district {cd % 100}".lower(), str(cd), places["dsny_district_codes"][str(cd)].lower()} | {n.strip().lower() for n in hood.replace("(", ",").replace(")", "").split(",")}
        rows.append({"place_id": did, "type": "District", "name": f"{boro} {cd % 100} ({hood})", "parent_id": did[:2], "aliases": "|".join(sorted(a for a in aliases if a))})
    out = pd.DataFrame(rows)

    c = kg_blocks.groupby("district")[COMPONENTS].sum()
    return out.merge(c.rename_axis("place_id").reset_index(), on="place_id", how="left")


# ---------- calls and sites ----------
def call_table(raw_311_calls, kg_places, kg_blocks, raw_pluto, metrics, places, data_window, blocks):
    """One row per trash request in the window: its KPI, district (from its community board), block (from its bbl, or the nearest
    lot for display only: block_from says which), site and a repeat flag (another request of the same KPI at the same site in the
    previous 28 days)."""
    start, end = _window(data_window)
    kpi_of = {ct: kpi for kpi, spec in metrics["kpis"].items() for ct in spec["complaint_types"]}
    board_number = {b["board"]: b["number"] for b in places["boroughs"].values()}
    district_ids = set(kg_places.place_id[kg_places.type == "District"])

    def board_district(s):
        num, _, boro = str(s).partition(" ")
        return _district_id(board_number[boro] * 100 + int(num), places) if boro in board_number and num.isdigit() else None

    c = raw_311_calls.reset_index(drop=True)
    c["day"] = pd.to_datetime(c.created_date.str[:10])
    c = c[(c.day >= start) & (c.day <= end)].copy()
    c["kpi"] = c.complaint_type.map(kpi_of)
    c["district"] = c.community_board.map(board_district)
    c = c[c.district.isin(district_ids)].copy()
    c["lat"], c["lon"] = pd.to_numeric(c.latitude, errors="coerce"), pd.to_numeric(c.longitude, errors="coerce")
    code = pd.to_numeric(c.bbl, errors="coerce") // 10000
    c["block_id"] = code.map(kg_blocks.set_index("block_code").block_id).values
    c["block_from"] = np.where(c.block_id.notna(), "bbl", None)
    missing = c.block_id.isna().values
    c.loc[missing, "block_id"] = nearest_block(c.lat.values[missing], c.lon.values[missing], raw_pluto, kg_blocks, blocks["nearest_lot_max_m"])
    c.loc[missing & c.block_id.notna().values, "block_from"] = "nearest"
    c["address"] = c.incident_address.fillna("").str.upper().str.strip()
    point = c.lat.round(4).astype(str) + "," + c.lon.round(4).astype(str)
    c["site_id"] = np.where(c.address != "", c.address, np.where(c.lat.notna(), point, None))
    c["site_id"] = np.where(pd.notna(c.site_id), c.site_id + " | " + c.district, None)
    c = c.sort_values(["day", "unique_key"])
    c["prev_day"] = c.dropna(subset=["site_id"]).groupby(["kpi", "site_id"]).day.shift(1)
    c["repeat"] = ((c.day - c.prev_day).dt.days <= 28).astype(int)
    cols = ["unique_key", "day", "kpi", "complaint_type", "descriptor", "district", "block_id", "block_from", "site_id", "address", "lat", "lon", "repeat"]
    return c[cols].reset_index(drop=True)


def site_table(kg_calls, data_window, kg_tables):
    """Every site with a trash request in the last site_calls_days days: its address (or rounded location), district, block and median coordinates."""
    end = pd.Timestamp(data_window["end"])
    recent = kg_calls[kg_calls.day > end - pd.Timedelta(days=kg_tables["site_calls_days"])]
    s = recent.dropna(subset=["site_id"]).groupby("site_id").agg(address=("address", "first"), district=("district", "first"), block_id=("block_id", "first"),
                                                                     lat=("lat", "median"), lon=("lon", "median"))
    return s.reset_index()


def recent_calls(kg_calls, data_window, kg_tables):
    """Request-level calls for the last site_calls_days days of the window: what the chat exposes at site level."""
    end = pd.Timestamp(data_window["end"])
    return kg_calls[kg_calls.day > end - pd.Timedelta(days=kg_tables["site_calls_days"])].drop(columns=["address", "lat", "lon"]).reset_index(drop=True)


# ---------- observations ----------
def block_calls_daily(kg_calls, kg_blocks, data_window, kg_tables):
    """Calls by block, day and KPI (and repeats) for the last block_calls_days days: block counts for the chat. Int-coded to stay small."""
    end = pd.Timestamp(data_window["end"])
    c = kg_calls[(kg_calls.day > end - pd.Timedelta(days=kg_tables["block_calls_days"])) & kg_calls.block_id.notna()]
    c = c.assign(block_idx=c.block_id.map(kg_blocks.set_index("block_id").block_idx))
    out = c.groupby(["block_idx", "day", "kpi"]).agg(n=("unique_key", "size"), repeat=("repeat", "sum")).reset_index()
    return out.astype({"block_idx": "int32", "n": "int16", "repeat": "int16"})


def daily_observations(kg_calls, raw_permits, raw_weather, kg_calendar_days, kg_blocks, data_window):
    """KPI and repeat-call counts by district and day, permits by district and day, and city-day drivers (weather, calendar)."""
    start, end = _window(data_window)
    days = pd.date_range(start, end)
    daily = [kg_calls.groupby(["kpi", "district", "day"]).size().rename("value").reset_index().rename(columns={"kpi": "metric_id", "district": "place_id"})]
    rep = kg_calls[kg_calls.repeat == 1].groupby(["kpi", "district", "day"]).size().rename("value").reset_index()
    rep["metric_id"] = "repeat_calls_" + rep.kpi
    daily.append(rep.drop(columns="kpi").rename(columns={"district": "place_id"}))

    pm = raw_permits.assign(day=pd.to_datetime(raw_permits.issued_date.str[:10], errors="coerce"))
    pm["district"] = (pd.to_numeric(pm.bbl, errors="coerce") // 10000).map(kg_blocks.set_index("block_code").district)
    pm = pm[(pm.day >= start) & (pm.day <= end)].dropna(subset=["district"])
    p = pm.groupby(["district", "day"]).size().rename("value").reset_index().rename(columns={"district": "place_id"})
    p["metric_id"] = "construction_permits"
    daily.append(p)

    w = pd.DataFrame(raw_weather["daily"])
    w = w.set_index(pd.to_datetime(w.time)).reindex(days)
    cal = kg_calendar_days.set_index("day").reindex(days)
    city = pd.DataFrame({"temp_max": w.temperature_2m_max.values, "rain_mm": w.precipitation_sum.values, "snowfall_cm": w.snowfall_sum.values,
                         "wind_max": w.wind_speed_10m_max.values, "collection_suspended": cal.holiday.values, "asp_suspended": cal.asp.values,
                         "moving_days": cal.moving.values}, index=days)
    cl = city.stack().rename("value").reset_index()
    cl.columns = ["day", "metric_id", "value"]
    cl["place_id"] = "NYC"
    daily.append(cl)

    obs = pd.concat([d[["metric_id", "place_id", "day", "value"]] for d in daily], ignore_index=True)
    obs = obs[obs.value.notna()]
    obs["period"] = obs.day.dt.strftime("%Y-%m-%d")
    return obs[["metric_id", "place_id", "period", "value"]]


def descriptor_daily(kg_calls):
    """Requests by district, day, KPI and 311 descriptor, so descriptor shares are available for any window, not only the recent one."""
    d = kg_calls.assign(descriptor=kg_calls.descriptor.fillna("")).groupby(["district", "day", "kpi", "descriptor"]).size().rename("n").reset_index()
    d["day"] = d.day.dt.strftime("%Y-%m-%d")
    return d


def monthly_observations(raw_tonnage, kg_places, places, data_window):
    """Refuse tons collected by district and month (DSNY monthly tonnage report)."""
    start, end = _window(data_window)
    months = {str(p) for p in pd.period_range(start, end, freq="M")}
    board_number = {b["board"]: b["number"] for b in places["boroughs"].values()}
    district_ids = set(kg_places.place_id[kg_places.type == "District"])
    t = raw_tonnage.copy()
    t["cd"] = t.borough.str.upper().map(board_number) * 100 + pd.to_numeric(t.communitydistrict, errors="coerce")
    t["period"] = t.month.str.replace(" / ", "-")
    t = t[t.cd.notna() & t.period.isin(months)]
    t["place_id"] = t.cd.map(lambda cd: _district_id(cd, places))
    t = t[t.place_id.isin(district_ids)]
    t = t.groupby(["place_id", "period"]).refusetonscollected.apply(lambda s: s.astype(float).sum()).rename("value").reset_index()
    t["metric_id"] = "refuse_tons"
    return t[["metric_id", "place_id", "period", "value"]]


def context_events(kg_calendar_days, raw_weather, data_window, kg_tables):
    """Dated events in the window: DSNY holidays, ASP suspension days, snow, heavy rain and heat days, and 311 data breaks."""
    start, end = _window(data_window)
    cal = kg_calendar_days[(kg_calendar_days.day >= start) & (kg_calendar_days.day <= end)]
    w = pd.DataFrame(raw_weather["daily"])
    w = w.set_index(pd.to_datetime(w.time)).reindex(pd.date_range(start, end))
    th = kg_tables["context_thresholds"]
    ctx = [(f"{r.day:%Y-%m-%d}", "City", "NYC", "collection_suspended", f"DSNY holiday, no collection: {r.holiday_name}") for r in cal[cal.holiday > 0].itertuples()]
    ctx += [(f"{r.day:%Y-%m-%d}", "City", "NYC", "asp_suspended", f"Alternate side parking suspended for {r.asp_name}, so street sweeping (mechanical broom) was skipped") for r in cal[cal.asp > 0].itertuples()]
    ctx += [(f"{d:%Y-%m-%d}", "City", "NYC", "snow", f"Snowfall {v:.1f} cm") for d, v in w.snowfall_sum.items() if v >= th["snow_cm"]]
    ctx += [(f"{d:%Y-%m-%d}", "City", "NYC", "heavy_rain", f"Rain {v:.0f} mm") for d, v in w.precipitation_sum.items() if v >= th["heavy_rain_mm"]]
    ctx += [(f"{d:%Y-%m-%d}", "City", "NYC", "heat", f"High of {v:.0f} C") for d, v in w.temperature_2m_max.items() if v >= th["heat_c"]]
    ctx += [(b["date"], b["scope_type"], b["place_id"], b["kind"], b["description"]) for b in kg_tables["data_breaks"]]
    return pd.DataFrame(ctx, columns=["date", "scope_type", "place_id", "kind", "description"])
