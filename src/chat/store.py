"""Metric values for any place, site and window of days.

Observations are wide frames (days or months x districts, or the city). A borough or the city sums (or averages) its districts;
a district inherits city values (weather, calendar), and the result says so. A site's KPI counts come from its request-level
calls, which cover the recent window only (SITE_START to SITE_END); its other values are its district's. Values never split down.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from .graph import CATALOG, DAYS, KPIS, LEVELS, METRIC, NAME_OF, SITE_END, SITE_START, SITES, TYPE_OF, ancestor, is_site, nodes_of, under

daily_long = CATALOG.load("final_observations_daily")
monthly_long = CATALOG.load("final_observations_monthly")
places = CATALOG.load("final_places")
calls = CATALOG.load("final_calls_recent")
calls["day"] = pd.to_datetime(calls.day)
descriptors = CATALOG.load("final_descriptors_daily")
descriptors["day"] = pd.to_datetime(descriptors.day)

DISTRICTS = nodes_of("District")
DAILY, MONTHLY, STATIC = {}, {}, {}
for m, g in daily_long.groupby("metric_id"):
    level = METRIC[m]["measured_on"] if m in METRIC else "District"
    frame = g.pivot(index="period", columns="place_id", values="value")
    frame.index = pd.to_datetime(frame.index)
    frame = frame.reindex(index=DAYS, columns=nodes_of(level))
    DAILY[m] = frame if METRIC.get(m, {}).get("rollup") == "mean" else frame.fillna(0.0)
for k in KPIS:
    for m in (k, f"repeat_calls_{k}"):
        DAILY.setdefault(m, pd.DataFrame(0.0, index=DAYS, columns=DISTRICTS))
for m, g in monthly_long.groupby("metric_id"):
    MONTHLY[m] = g.pivot(index="period", columns="place_id", values="value").reindex(columns=DISTRICTS).fillna(0.0)
district_rows = places[places.type == "District"].set_index("place_id")
for m, spec in METRIC.items():
    if spec["kind"] == "component":
        STATIC[m] = district_rows[m].reindex(DISTRICTS).fillna(0.0)


class NotReportable(ValueError):
    pass


def _site_window(start, end):
    if pd.Timestamp(start) < SITE_START:
        raise NotReportable(f"request-level calls cover {SITE_START.date()} to {SITE_END.date()} only; "
                            f"for an earlier window use the district, or get_metric_series with by_descriptor for district descriptors")


@lru_cache(maxsize=None)
def members(entity_id, level):
    """The places at level whose values make up entity_id, and the place they belong to (entity_id itself, or the place it inherits from)."""
    if LEVELS.index(TYPE_OF[entity_id]) > LEVELS.index(level):
        return tuple(under(entity_id, level)), entity_id
    if TYPE_OF[entity_id] == level:
        return (entity_id,), entity_id
    above = ancestor(entity_id, level)
    return (above,), above


def site_calls(site_id, kpi=None, start=None, end=None):
    c = calls[calls.site_id == site_id]
    if kpi:
        c = c[c.kpi == kpi]
    if start is not None:
        c = c[(c.day >= pd.Timestamp(start)) & (c.day <= pd.Timestamp(end))]
    return c


def raw_value(metric, entity_id, start, end):
    """A metric's value for a place or site over [start, end]: summed or averaged as the metric's roll-up says."""
    if is_site(entity_id) and (metric in KPIS or metric.startswith("repeat_calls_")):
        _site_window(start, end)
        kpi = metric.removeprefix("repeat_calls_")
        c = site_calls(entity_id, kpi, start, end)
        return float(c.repeat.sum() if metric.startswith("repeat_calls_") else len(c)), entity_id
    spec = METRIC.get(metric, {"measured_on": "District", "time_grain": "day", "rollup": "sum", "time_rollup": "sum"})
    cols, owner = members(entity_id, spec["measured_on"])
    rollup = spec.get("rollup", "sum")
    if owner != entity_id:
        if spec["measured_on"] != "City" and rollup == "sum":
            raise NotReportable(f"{metric} is measured per {spec['measured_on']}: report it for a {spec['measured_on']} or above, not a {TYPE_OF[entity_id]}. Values never split down.")
        return raw_value(metric, owner, start, end)[0], owner
    if rollup == "ratio":
        num, den = raw_value(spec["numerator"], entity_id, start, end)[0], raw_value(spec["denominator"], entity_id, start, end)[0]
        return (num / den * spec.get("scale", 1) if den else np.nan), owner
    grain = spec["time_grain"]
    if grain == "static":
        return float(STATIC[metric][list(cols)].sum()), owner
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    if grain == "month":
        total = 0.0
        for period, row in MONTHLY[metric][list(cols)].iterrows():
            p = pd.Period(period, freq="M")
            overlap = (min(e, p.end_time.normalize()) - max(s, p.start_time)).days + 1
            if overlap > 0:
                total += row.sum() * overlap / p.days_in_month
        return total, owner
    frame = DAILY[metric].loc[s:e, list(cols)]
    if frame.empty:
        return np.nan, owner
    if rollup == "mean" or spec.get("time_rollup") == "mean":
        return float(np.nanmean(frame.values)), owner
    if rollup == "max" and spec.get("time_rollup") == "max":
        return float(np.nanmax(frame.values)), owner
    return float(frame.values.sum()), owner


def value(metric, entity_id, start, end):
    v, owner = raw_value(metric, entity_id, start, end)
    return v, (None if owner == entity_id else owner)


def per_day(metric, entity_id, start, end):
    """Sum metrics as a daily rate, so windows of different length compare; mean and flag metrics as they are."""
    spec = METRIC.get(metric, {})
    v, owner = value(metric, entity_id, start, end)
    additive = spec.get("rollup", "sum") == "sum" and spec.get("time_rollup", "sum") == "sum" and spec.get("time_grain") != "static"
    if additive or metric in KPIS:
        v = v / ((pd.Timestamp(end) - pd.Timestamp(start)).days + 1)
    return v, owner


def kpi_rate_per_1k(kpi, entity_id, start, end):
    """Calls in the window per 1,000 residential units (districts and above; a site has no housing count)."""
    if is_site(entity_id):
        return np.nan
    n = value(kpi, entity_id, start, end)[0]
    units = value("residential_units", entity_id, start, end)[0]
    return n / units * 1000 if units else np.nan


def repeat_share(kpi, entity_id, start, end):
    n = value(kpi, entity_id, start, end)[0]
    r = value(f"repeat_calls_{kpi}", entity_id, start, end)[0]
    return r / n if n else np.nan


def kpi_daily(kpi, entity_id):
    """A KPI's daily counts: summed over districts, or a site's own counts over the recent window."""
    if is_site(entity_id):
        c = site_calls(entity_id, kpi)
        return c.groupby("day").size().reindex(pd.date_range(SITE_START, SITE_END), fill_value=0).astype(float)
    cols, _ = members(entity_id, "District")
    return DAILY[kpi][list(cols)].sum(axis=1)


def driver_daily(metric, entity_id):
    """A day-grain driver's daily series for a place (rolled up, or inherited: a site uses its district's)."""
    spec = METRIC[metric]
    cols, _ = members(entity_id, spec["measured_on"])
    frame = DAILY[metric][list(cols)]
    return frame.mean(axis=1) if spec.get("rollup") == "mean" else frame.sum(axis=1)


def place_calls(entity_id, kpi=None, start=None, end=None):
    """Request-level calls for a place or site; the recent window only."""
    if start is not None:
        _site_window(start, end)
    if is_site(entity_id):
        return site_calls(entity_id, kpi, start, end)
    c = calls if TYPE_OF[entity_id] == "City" else calls[calls.district.isin(set(members(entity_id, "District")[0]))]
    if kpi:
        c = c[c.kpi == kpi]
    if start is not None:
        c = c[(c.day >= pd.Timestamp(start)) & (c.day <= pd.Timestamp(end))]
    return c


def descriptor_counts(kpi, entity_id, start, end):
    """Requests by 311 descriptor: from the daily district table for places (any window), from request-level calls for a site."""
    if is_site(entity_id):
        return place_calls(entity_id, kpi, start, end).descriptor.fillna("").value_counts()
    d = descriptors[(descriptors.day >= pd.Timestamp(start)) & (descriptors.day <= pd.Timestamp(end))]
    if TYPE_OF[entity_id] != "City":
        d = d[d.district.isin(set(members(entity_id, "District")[0]))]
    if kpi:
        d = d[d.kpi == kpi]
    return d.groupby("descriptor").n.sum().sort_values(ascending=False)


def site_label(site_id):
    s = SITES.loc[site_id]
    return {"id": site_id, "name": s.address or site_id, "type": "Site", "district": NAME_OF[s.district],
            "lat": None if pd.isna(s.lat) else round(float(s.lat), 5), "lon": None if pd.isna(s.lon) else round(float(s.lon), 5)}
