"""Calculations behind the tools: rolling windows, comparisons with the window before, series over time, peers and rankings. The model
layer is in model_view.py.

A window is a rolling week (7 days) or month (28 days) ending on the current day, or on an end date for a dated question.
Every comparison is against the window of the same length just before it. Results are numbers only; nothing is classed as a problem.
"""
from functools import lru_cache

import numpy as np
import pandas as pd

from . import store
from .graph import (BLOCK_START, DATA_END, DATA_START, KPIS, LEVELS, METRIC, NAME_OF, SETTINGS, SITE_START, TYPE_OF, ancestor, is_block, is_site,
                    under)
from .store import NotReportable, kpi_rate_per_1k, per_day, value

PERIODS = {"week": 7, "month": 28}
BLOCK_DRIVER_MIN = SETTINGS["tools"]["block_driver_min"]
PEER_PARENT = SETTINGS["analysis"]["peer_level_parent"]
GRAINS = {"day": "D", "week": "W-SUN", "month": "M", "quarter": "Q", "year": "Y"}


def clean(x, digits=3):
    return None if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))) else round(float(x), digits)


def series(metric, place_id, start=None, end=None, grain="month"):
    """A KPI or driver over time for one place, block or site, summed (or averaged) by day, week (Monday to Sunday), month, quarter or year:
    what get_metric_series returns and the trend chart draws. A block or site asking for a district driver gets its district's values, and
    a window starting before a block's or site's coverage starts at it; both say so in note."""
    spec = METRIC[metric]
    note = None
    if (is_site(place_id) or is_block(place_id)) and metric not in KPIS and spec["measured_on"] == "District":
        d = ancestor(place_id, "District")
        place_id, note = d, f"{metric} is measured by district: these are {NAME_OF[d]}'s values"
    s, e = pd.Timestamp(start or DATA_START), min(pd.Timestamp(end or DATA_END), DATA_END)
    if is_site(place_id) and s < SITE_START:
        s, note = SITE_START, f"request-level calls for an address start {SITE_START.date()}"
    if is_block(place_id) and metric in KPIS and s < BLOCK_START:
        s, note = BLOCK_START, f"block counts start {BLOCK_START.date()}"
    freq = GRAINS.get(grain)
    if not freq:
        raise ValueError(f"grain must be {', '.join(GRAINS)}")
    out = {"place_id": place_id, "metric": metric, "window": [str(s.date()), str(e.date())]}
    if spec["time_grain"] == "static":
        return {**out, "value": clean(value(metric, place_id, s, e)[0]), "note": "static driver: one value for the whole window"}
    if spec["time_grain"] == "month":
        ser = {str(q): clean(value(metric, place_id, q.start_time, min(q.end_time.normalize(), e))[0], 2) for q in pd.period_range(s, e, freq="M")}
        return {**out, "grain": "month", "series": ser, **({"note": note} if note else {})}
    d = (store.kpi_daily(metric, place_id) if metric in KPIS else store.driver_daily(metric, place_id)).loc[s:e]
    how = "mean" if spec.get("rollup") == "mean" or spec.get("time_rollup") == "mean" else "max" if spec.get("time_rollup") == "max" else "sum"
    ser = getattr(d.groupby(d.index.to_period(freq)), how)()
    label = (lambda q: str(q.start_time.date())) if grain == "week" else str
    out.update({"grain": grain, "aggregation": how, "series": {label(k): clean(v, 2) for k, v in ser.items()}})
    partial = [label(q) for q in ser.index if q.start_time < s or q.end_time.normalize() > e]
    if partial:
        out["partial_periods"] = partial
    if metric in KPIS and spec.get("guidance"):
        out["how_to_read"] = spec["guidance"]
    if note:
        out["note"] = note
    if metric not in KPIS:
        owner = store.members(place_id, spec["measured_on"])[1]
        if owner != place_id:
            out["inherited_from"] = owner
    return out


def window(end=None, period="month"):
    """A rolling week or month ending on the current day (the latest data) or on an end date."""
    if period not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    e = min(pd.Timestamp(end) if end else DATA_END, DATA_END)
    s = e - pd.Timedelta(days=PERIODS[period] - 1)
    if s < DATA_START:
        raise ValueError(f"data starts {DATA_START.date()}; the window {s.date()} to {e.date()} starts before it")
    return s, e


def previous_window(s, e):
    """The window of the same length just before [s, e]."""
    n = (e - s).days + 1
    ps, pe = s - pd.Timedelta(days=n), s - pd.Timedelta(days=1)
    if ps < DATA_START:
        raise ValueError(f"no previous window before {s.date()}: data starts {DATA_START.date()}")
    return ps, pe


def gap(a, b):
    return (a - b) / b if b else np.nan


def change(metric, place_id, s, e):
    """The window against the window just before it. KPIs: counts and the percent change; drivers: daily values and the percent change.
    Also the same change one window earlier, to show whether the window before was itself unusual."""
    ps, pe = previous_window(s, e)
    out = {"window": [str(s.date()), str(e.date())], "previous_window": [str(ps.date()), str(pe.date())]}
    if metric in KPIS:
        n, pn = value(metric, place_id, s, e)[0], value(metric, place_id, ps, pe)[0]
        out.update({"count": int(n), "previous_count": int(pn), "change": clean(gap(n, pn))})
        try:
            pps, ppe = previous_window(ps, pe)
            out["previous_window_change"] = clean(gap(pn, value(metric, place_id, pps, ppe)[0]))
        except ValueError:
            out["previous_window_change"] = None
        return out
    r, owner = per_day(metric, place_id, s, e)
    b, _ = per_day(metric, place_id, ps, pe)
    out.update({"per_day": clean(r), "previous_per_day": clean(b), "change": clean(gap(r, b))})
    if owner:
        out["inherited_from"] = owner
    return out


def peers_of(place_id):
    """Places or blocks of the same level in the same parent (blocks in a district, districts in a borough); sites have no peers."""
    level = TYPE_OF[place_id]
    parent_level = PEER_PARENT.get(level)
    if not parent_level:
        return []
    return [p for p in under(ancestor(place_id, parent_level), level) if p != place_id]


def percentile(own, others):
    others = [o for o in others if o is not None and not np.isnan(o)]
    if own is None or np.isnan(own) or not others:
        return None
    return round(float(np.mean([o < own for o in others]) + 0.5 * np.mean([o == own for o in others])), 2)


def rank_sites(kpi, scope, s, e, by="change", order="highest", n=10, min_calls=3):
    """Sites inside scope by request count, or by change against the window before. Counts work for a week or a month (the whole
    recent window of request-level calls); a change needs the window before inside it too, so only a week."""
    extra = {}
    if by == "rate":
        by, extra["ranked_by"] = "count", "request count: sites have no housing count, so they can't rank by calls per 1,000 units"
    window = f"the recent window of request-level calls ({store.SITE_START.date()} to {store.SITE_END.date()})"
    if s < store.SITE_START:
        raise NotReportable(f"sites rank only within {window}")
    ps, pe = previous_window(s, e)
    has_before = ps >= store.SITE_START
    if by == "change" and not has_before:
        raise NotReportable(f"{window} holds a week and the week before but not a month and the month before: for change use period week, "
                            f"or rank by count over the month")
    c = store.place_calls(scope, None if kpi == "all" else kpi, ps if has_before else s, e)
    t = pd.DataFrame({"count": c[c.day >= s].groupby("site_id").size()})
    if has_before:
        t["previous_count"] = c[c.day <= pe].groupby("site_id").size()
    t = t.fillna(0).astype(int)
    if by == "change":
        t = t[t.max(axis=1) >= min_calls]
        t["change"] = [clean(gap(a, b)) for a, b in zip(t["count"], t.previous_count)]
        t = t[t.change.notna()]
    else:
        t = t[t["count"] > 0]
    t = t.sort_values([by, "count"] if by == "change" else ["count"], ascending=order != "highest")
    rows = [{**store.site_label(site), "count": int(r["count"]),
             **({"previous_count": int(r.previous_count), "change": clean(gap(r["count"], r.previous_count))} if has_before else {})}
            for site, r in t.head(n).iterrows()]
    rest = t.iloc[n:]
    sites_by_count = t["count"].value_counts().sort_index(ascending=False)
    extra["not_shown"] = {"sites": len(rest), "requests": int(rest["count"].sum()), **({"previous_requests": int(rest.previous_count.sum())} if has_before else {})}
    extra["addresses_by_request_count"] = {f"{c} request" + ("s" if c != 1 else ""): int(n_) for c, n_ in sites_by_count.items() if c > 0}
    if not has_before:
        extra["previous_window"] = None
    return rows, len(t), extra


def rank_blocks(kpi, scope, s, e, by="count", order="highest", n=10, min_calls=3):
    """Blocks inside scope by calls in the window, change against the window before, or calls per 1,000 residential units (blocks with at
    least block_rate_min_units units). Both windows must lie in the block window."""
    ps, pe = previous_window(s, e)
    blocks = under(scope, "Block")
    k = None if kpi == "all" else kpi
    t = pd.DataFrame({"count": store.block_counts(k, blocks, s, e), "previous_count": store.block_counts(k, blocks, ps, pe)})
    units = store.STATIC["residential_units"].reindex(blocks)
    t["calls_per_1k_units"] = np.where(units >= store.BLOCK_RATE_MIN_UNITS, t["count"] / units * 1000, np.nan)
    t["change"] = [gap(a, b) for a, b in zip(t["count"], t.previous_count)]
    if by == "change":
        t = t[t[["count", "previous_count"]].max(axis=1) >= min_calls]
    key = {"change": "change", "rate": "calls_per_1k_units", "count": "count"}[by]
    t = t[t[key].notna() & ((t["count"] > 0) if by != "change" else True)]
    t = t.sort_values([key, "count"], ascending=order != "highest")
    rows = [{**store.block_label(b), "count": int(r["count"]), "previous_count": int(r.previous_count), "change": clean(r.change),
             "calls_per_1k_units": clean(r.calls_per_1k_units, 2)} for b, r in t.head(n).iterrows()]
    extra = {"blocks_in_scope": len(blocks), "blocks_with_calls": int((t["count"] > 0).sum())}
    if by == "rate":
        extra["rate_note"] = f"calls per 1,000 residential units, for blocks with at least {store.BLOCK_RATE_MIN_UNITS} units"
    return rows, len(t), extra


def rank(kpi, level, scope, s, e, by="change", order="highest", n=10, min_calls=10):
    """Places of one level inside scope, by change against the window before, by calls per 1,000 residential units, or by count.
    kpi="all" ranks each place once on all six trash KPIs combined, and names the KPIs that moved most inside it."""
    if level == "Site":
        return rank_sites(kpi, scope, s, e, by, order, n)
    if level == "Block":
        return rank_blocks(kpi, scope, s, e, by, order, n)
    ps, pe = previous_window(s, e)
    kpis = KPIS if kpi == "all" else [kpi]
    rows = []
    for p in under(scope, level):
        counts = {k: (int(value(k, p, s, e)[0]), int(value(k, p, ps, pe)[0])) for k in kpis}
        cnt, prev = sum(c for c, _ in counts.values()), sum(q for _, q in counts.values())
        if by == "change" and max(cnt, prev) < min_calls:
            continue
        units = value("residential_units", p, s, e)[0]
        row = {"id": p, "name": NAME_OF[p], "count": cnt, "previous_count": prev, "change": clean(gap(cnt, prev)),
               "calls_per_1k_units": clean(cnt / units * 1000, 2) if units else None}
        if kpi == "all" and by == "change":
            moved = sorted(counts.items(), key=lambda kv: -abs(kv[1][0] - kv[1][1]))[:2]
            row["kpis_that_moved_most"] = [{"kpi": k, "count": c, "previous_count": q, "change": clean(gap(c, q))} for k, (c, q) in moved]
        elif kpi == "all":
            row["largest_kpis"] = [{"kpi": k, "count": c} for k, (c, _) in sorted(counts.items(), key=lambda kv: -kv[1][0])[:2]]
        rows.append(row)
    key = {"change": "change", "rate": "calls_per_1k_units", "count": "count"}[by]
    rows = [r for r in rows if r[key] is not None]
    rows.sort(key=lambda r: r[key], reverse=(order == "highest"))
    return rows[:n], len(rows), {}


def block_driver_values(metric, block_ids):
    """A block trait (a ratio of block components) for each block, NaN where its denominator is below block_driver_min."""
    spec = METRIC[metric]
    num, den = store.STATIC[spec["numerator"]].reindex(block_ids), store.STATIC[spec["denominator"]].reindex(block_ids)
    return (num / den * spec.get("scale", 1)).where(den >= max(BLOCK_DRIVER_MIN.get(spec["denominator"], 0), 1e-9))


def rank_driver(metric, level, scope, s, e, by="value", order="highest", n=10):
    """Places or blocks inside scope by a driver: its value over the window (a ratio as it is, a sum in total or, with by rate, per 1,000
    residential units), or its change per day against the window before. A citywide driver is the same everywhere, and a driver is never
    ranked below the level it is measured on. Blocks need a large enough denominator (block_driver_min)."""
    spec = METRIC[metric]
    on = spec["measured_on"]
    if on == "City":
        raise NotReportable(f"{metric} is citywide (one value for the whole city each day), so every place has the same value and there is nothing to rank")
    if LEVELS.index(level) < LEVELS.index(on):
        raise NotReportable(f"{metric} is measured per {on.lower()}: rank {on.lower()}s or larger places")
    static, notes = spec["time_grain"] == "static", []
    if by == "change" and static:
        by = "value"
        notes.append(f"{metric} does not change over time, so places are ranked by its value")
    if by == "rate" and spec.get("rollup") != "sum":
        by = "value"
        notes.append(f"{metric} is already relative ({spec.get('unit')}), so places are ranked by its value")
    by = "value" if by == "count" else by
    members = under(scope, level)
    unit = f"{spec.get('unit', '')} per 1,000 residential units".strip() if by == "rate" else spec.get("unit", "")
    if level == "Block":
        vals = block_driver_values(metric, members).dropna().sort_values(ascending=order != "highest")
        rows = [{**store.block_label(b), "value": clean(v, 4)} for b, v in vals.head(n).items()]
        notes.append(f"blocks with fewer than {BLOCK_DRIVER_MIN.get(spec['denominator'], 0)} {spec['denominator'].replace('_', ' ')} are left out")
        tied = int((vals == vals.iloc[0]).sum()) if len(vals) else 0
        if tied > 1:
            notes.append(f"{tied} blocks share the top value, {clean(vals.iloc[0], 4)}; the ones shown are examples, not a ranking among them")
        return rows, len(vals), {"measured_as": spec["description"], "unit": unit, "tied_at_top": tied, "note": "; ".join(notes)}
    rows = []
    for p in members:
        if by == "change":
            c = change(metric, p, s, e)
            rows.append({"id": p, "name": NAME_OF[p], "per_day": c["per_day"], "previous_per_day": c["previous_per_day"], "change": c["change"]})
            continue
        v = value(metric, p, s, e)[0]
        if by == "rate":
            units = value("residential_units", p, s, e)[0]
            v = v / units * 1000 if units else np.nan
        rows.append({"id": p, "name": NAME_OF[p], "value": clean(v, 4)})
    key = "change" if by == "change" else "value"
    rows = sorted((r for r in rows if r[key] is not None), key=lambda r: r[key], reverse=order == "highest")
    extra = {"measured_as": spec["description"], "unit": unit}
    if notes:
        extra["note"] = "; ".join(notes)
    return rows[:n], len(rows), extra


@lru_cache(maxsize=None)
def descriptor_shares(kpi, entity_id, s, e):
    counts = store.descriptor_counts(kpi, entity_id, s, e)
    return (counts / counts.sum()).round(3).head(8).to_dict() if counts.sum() else {}
