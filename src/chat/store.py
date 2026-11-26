"""Metric values for any place, block, site and window of days.

Observations are wide frames (days or months x districts, or the city). A borough or the city sums (or averages) its districts;
a district inherits city values (weather, calendar), and the result says so. Components (residential units, lots, restaurants,
baskets, lot area) are measured on blocks and summed up to districts, boroughs and the city. A block's KPI counts come from the
block-day table (BLOCK_START to BLOCK_END); a site's from its request-level calls (SITE_START to SITE_END). Values never split down.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from .graph import (BLOCK_END, BLOCK_OF_IDX, BLOCK_START, BLOCKS, CATALOG, DAYS, KPIS, LEVELS, METRIC, NAME_OF, SETTINGS, SITE_END, SITE_START, SITES, TYPE_OF,
                    ancestor, is_block, is_site, nodes_of, under)

daily_long = CATALOG.load("final_observations_daily")
monthly_long = CATALOG.load("final_observations_monthly")
calls = CATALOG.load("final_calls_recent")
calls["day"] = pd.to_datetime(calls.day)
descriptors = CATALOG.load("final_descriptors_daily")
descriptors["day"] = pd.to_datetime(descriptors.day)
block_days = CATALOG.load("final_block_calls_daily")
block_days["day"] = pd.to_datetime(block_days.day)
block_days["block_id"] = BLOCK_OF_IDX.reindex(block_days.block_idx).values
BLOCK_RATE_MIN_UNITS = SETTINGS["tools"]["block_rate_min_units"]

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
for m, spec in METRIC.items():
    if spec["kind"] == "component":
        STATIC[m] = BLOCKS[m].astype(float).fillna(0.0)


class NotReportable(ValueError):
    pass


def _site_window(start, end):
    if pd.Timestamp(start) < SITE_START:
        raise NotReportable(f"request-level calls cover {SITE_START.date()} to {SITE_END.date()} only; "
                            f"for an earlier window use the block or district, or get_metric_series with by_descriptor for district descriptors")


def _block_window(start, end):
    if pd.Timestamp(start) < BLOCK_START:
        raise NotReportable(f"block counts cover {BLOCK_START.date()} to {BLOCK_END.date()} only; for an earlier window use the district")


@lru_cache(maxsize=None)
def members(entity_id, level):
    """The places, blocks or sites at level whose values make up entity_id, and the one they belong to (entity_id itself, or what it inherits from)."""
    if LEVELS.index(TYPE_OF[entity_id]) > LEVELS.index(level):
        return tuple(under(entity_id, level)), entity_id
    if TYPE_OF[entity_id] == level:
        return (entity_id,), entity_id
    above = ancestor(entity_id, level)
    if above is None:
        raise NotReportable(f"{NAME_OF[entity_id]} has no {level.lower()}: its requests had no tax lot")
    return (above,), above


def site_calls(site_id, kpi=None, start=None, end=None):
    c = calls[calls.site_id == site_id]
    if kpi:
        c = c[c.kpi == kpi]
    if start is not None:
        c = c[(c.day >= pd.Timestamp(start)) & (c.day <= pd.Timestamp(end))]
    return c


def block_counts(kpi, block_ids, start, end, field="n"):
    """Calls (or repeats) per block in [start, end] for one KPI or all six (kpi None), as a Series over block_ids."""
    _block_window(start, end)
    d = block_days[(block_days.day >= pd.Timestamp(start)) & (block_days.day <= pd.Timestamp(end))]
    if kpi:
        d = d[d.kpi == kpi]
    return d.groupby("block_id")[field].sum().reindex(list(block_ids)).fillna(0).astype(float)


def raw_value(metric, entity_id, start, end):
    """A metric's value for a place, block or site over [start, end]: summed or averaged as the metric's roll-up says."""
    if (is_site(entity_id) or is_block(entity_id)) and (metric in KPIS or metric.startswith("repeat_calls_")):
        kpi = metric.removeprefix("repeat_calls_")
        if is_site(entity_id):
            _site_window(start, end)
            c = site_calls(entity_id, kpi, start, end)
            return float(c.repeat.sum() if metric.startswith("repeat_calls_") else len(c)), entity_id
        field = "repeat" if metric.startswith("repeat_calls_") else "n"
        return float(block_counts(kpi, [entity_id], start, end, field).iloc[0]), entity_id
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
        return float(STATIC[metric].reindex(list(cols)).sum()), owner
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
    """Calls in the window per 1,000 residential units: districts and above, and blocks with at least block_rate_min_units units (a site has no housing count)."""
    if is_site(entity_id):
        return np.nan
    units = value("residential_units", entity_id, start, end)[0]
    if not units or (is_block(entity_id) and units < BLOCK_RATE_MIN_UNITS):
        return np.nan
    return value(kpi, entity_id, start, end)[0] / units * 1000


def repeat_share(kpi, entity_id, start, end):
    n = value(kpi, entity_id, start, end)[0]
    r = value(f"repeat_calls_{kpi}", entity_id, start, end)[0]
    return r / n if n else np.nan


def kpi_daily(kpi, entity_id):
    """A KPI's daily counts: summed over districts, or a block's (block window) or site's (recent window) own counts."""
    if is_site(entity_id):
        c = site_calls(entity_id, kpi)
        return c.groupby("day").size().reindex(pd.date_range(SITE_START, SITE_END), fill_value=0).astype(float)
    if is_block(entity_id):
        d = block_days[(block_days.block_id == entity_id) & (block_days.kpi == kpi)]
        return d.groupby("day").n.sum().reindex(pd.date_range(BLOCK_START, BLOCK_END), fill_value=0).astype(float)
    cols, _ = members(entity_id, "District")
    return DAILY[kpi][list(cols)].sum(axis=1)


def driver_daily(metric, entity_id):
    """A day-grain driver's daily series for a place (rolled up, or inherited: a block or site uses its district's or the city's)."""
    spec = METRIC[metric]
    cols, _ = members(entity_id, spec["measured_on"])
    frame = DAILY[metric][list(cols)]
    return frame.mean(axis=1) if spec.get("rollup") == "mean" else frame.sum(axis=1)


def place_calls(entity_id, kpi=None, start=None, end=None):
    """Request-level calls for a place, block or site; the recent window only."""
    if start is not None:
        _site_window(start, end)
    if is_site(entity_id):
        return site_calls(entity_id, kpi, start, end)
    if is_block(entity_id):
        c = calls[calls.block_id == entity_id]
    else:
        c = calls if TYPE_OF[entity_id] == "City" else calls[calls.district.isin(set(members(entity_id, "District")[0]))]
    if kpi:
        c = c[c.kpi == kpi]
    if start is not None:
        c = c[(c.day >= pd.Timestamp(start)) & (c.day <= pd.Timestamp(end))]
    return c


def descriptor_counts(kpi, entity_id, start, end):
    """Requests by 311 descriptor: from the daily district table for places (any window), from request-level calls for a block or site."""
    if is_site(entity_id) or is_block(entity_id):
        return place_calls(entity_id, kpi, start, end).descriptor.fillna("").value_counts()
    d = descriptors[(descriptors.day >= pd.Timestamp(start)) & (descriptors.day <= pd.Timestamp(end))]
    if TYPE_OF[entity_id] != "City":
        d = d[d.district.isin(set(members(entity_id, "District")[0]))]
    if kpi:
        d = d[d.kpi == kpi]
    return d.groupby("descriptor").n.sum().sort_values(ascending=False)


def block_label(block_id):
    b = BLOCKS.loc[block_id]
    return {"id": block_id, "name": NAME_OF[block_id], "type": "Block", "district": NAME_OF[b.district], "residential_units": int(b.residential_units),
            "lat": None if pd.isna(b.lat) else round(float(b.lat), 5), "lon": None if pd.isna(b.lon) else round(float(b.lon), 5)}


def site_label(site_id):
    s = SITES.loc[site_id]
    block = s.block_id if isinstance(s.block_id, str) else None
    return {"id": site_id, "name": s.address or site_id, "type": "Site", **({"block": NAME_OF[block], "block_id": block} if block else {}), "district": NAME_OF[s.district],
            "lat": None if pd.isna(s.lat) else round(float(s.lat), 5), "lon": None if pd.isna(s.lon) else round(float(s.lon), 5)}


def label(entity_id):
    if is_site(entity_id):
        return site_label(entity_id)
    if is_block(entity_id):
        return block_label(entity_id)
    return {"id": entity_id, "name": NAME_OF[entity_id], "type": TYPE_OF[entity_id]}
