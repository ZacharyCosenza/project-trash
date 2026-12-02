"""The visuals shown under an answer: built here from the same functions the tools use, never from numbers the agent writes.

Each builder returns a spec that static/visuals.js draws, or raises NotShown when the visual would be too thin or too dense. Kinds:
- trend: one KPI or driver over time for 1-3 places (one place in counts, several in calls per 1,000 residential units);
- reasons: the conditions in the period and the time of year that raise (or lower) a block's chance or a place's expected blocks, as
  bars; a level view led by typical conditions becomes paired dots of the block against the median block in its district instead;
- ranking: the top 5 places or blocks by rate, count, chance or a driver's push, the named one highlighted; by change, a dumbbell;
- place_map, blocks_map, districts_map: the city's district outlines, zoomed to a place (with its block or address as a dot), to a
  district with its top 5 blocks numbered, or shaded across a borough or the city by rate or by a driver's push.
At most one visual per answer (enforced in agent.traced). Maps carry district ids and points only; the page fetches the outlines once.
"""
import numpy as np
import pandas as pd

from . import analysis as A
from . import model_view as MV
from . import store
from .graph import DATA_END, DRIVERS, KPIS, METRIC, NAME_OF, TYPE_OF, ancestor, is_block, is_site, under
from .names import display

MAX_LINES, MAX_POINTS, MAX_DAYS, TOP = 3, 60, 42, 5


class NotShown(ValueError):
    pass


def _plain(metric):
    return display(metric)


def _cap(text):
    return text[:1].upper() + text[1:]


def _in(place_id):
    """'in Bushwick', 'in the Bronx', 'on the Summit Avenue & Ogden Avenue block'."""
    name = NAME_OF[place_id]
    if is_block(place_id):
        return f"on the {name}"
    return f"in the {name}" if place_id == "BX" else f"in {name}"


def _unit(spec):
    return {"C": "°C"}.get(spec.get("unit", ""), spec.get("unit", ""))


def _source():
    return f"NYC 311 and city data, through {DATA_END.date()}"


def _fmt(x, digits=1):
    return f"{x:,.0f}" if abs(x) >= 100 or float(x).is_integer() else f"{x:,.{digits}f}"


def trend(metric, place_ids, start=None, end=None, grain="month"):
    """One line per place: counts for one place, calls per 1,000 residential units for several. Partial periods are dropped."""
    if metric not in METRIC or METRIC[metric]["kind"] == "component":
        raise NotShown(f"unknown metric {metric}")
    if not 1 <= len(place_ids) <= MAX_LINES:
        raise NotShown(f"a trend shows 1 to {MAX_LINES} places")
    spec = METRIC[metric]
    if spec["time_grain"] == "static":
        raise NotShown(f"{metric} does not change over time")
    several = len(place_ids) > 1
    if several and metric not in KPIS and spec["measured_on"] == "City":
        raise NotShown(f"{metric} is citywide, so every place has the same line")
    outs = [A.series(metric, p, start, end, grain) for p in place_ids]
    if grain == "day" and max(len(o.get("series", {})) for o in outs) > MAX_DAYS:
        grain = "week"
        outs = [A.series(metric, p, start, end, grain) for p in place_ids]
    notes, sers = [], []
    for out in outs:
        if "series" not in out:
            raise NotShown(out.get("note", "no series"))
        partial = set(out.get("partial_periods", []))
        if partial:
            notes.append(f"{', '.join(sorted(partial))} left out: only partly in the data")
        if out.get("note") and (start or "start" not in out["note"]):
            notes.append(out["note"])
        ser = {k: v for k, v in out["series"].items() if k not in partial}
        if several and metric in KPIS:
            units = store.value("residential_units", out["place_id"], *out["window"])[0]
            if not units or (is_block(out["place_id"]) and units < store.BLOCK_RATE_MIN_UNITS):
                raise NotShown(f"{NAME_OF[out['place_id']]} has too few homes for calls per 1,000 residential units")
            ser = {k: (None if v is None else round(v / units * 1000, 3)) for k, v in ser.items()}
        sers.append(ser)
    x = [k for k in sers[0] if all(k in s for s in sers)]
    if len(x) < 3:
        raise NotShown("fewer than 3 points")
    if len(x) > MAX_POINTS:
        raise NotShown(f"{len(x)} points is too many to read: use a coarser grain")
    lines = [{"name": NAME_OF[o["place_id"]], "values": [s[k] for k in x]} for o, s in zip(outs, sers)]
    what = f"{_plain(metric)} calls" if metric in KPIS else _plain(metric)
    unit = "calls per 1,000 residential units" if several and metric in KPIS else ("calls" if metric in KPIS else _unit(spec))
    where = "" if several else f" {_in(outs[0]['place_id'])}"
    return {"kind": "trend", "title": f"{_cap(what)}{where}, by {grain}", "subtitle": f"{x[0]} to {x[-1]}" + (f" · {unit}" if unit else ""), "grain": grain,
            "x": x, "lines": lines, "note": "; ".join(dict.fromkeys(notes)) or None, "source": _source()}


def _view(place_id, kpi, view, period, end_date):
    if view in ("level", "change"):
        s, e = A.window(end_date or None, period)
        if view == "level":
            return MV.level_view(place_id, kpi, s, e)
        return MV.change_view(place_id, kpi, s, e, *A.previous_window(s, e))
    if view in ("next", "next_change"):
        return MV.forecast(place_id, kpi, "level" if view == "next" else "change")
    raise NotShown("view must be level, change, next or next_change")


def _typical(item):
    return item["kind"] in (MV.KIND["baseline"], MV.PLACE_KIND["baseline"])


def reasons(place_id, kpi, view="level", direction="raising", period="month", end_date=None):
    """Bars for the conditions in the period and the time of year in the list matching the question; typical conditions as paired dots."""
    if direction not in ("raising", "lowering"):
        raise NotShown("direction must be raising or lowering")
    v = _view(place_id, kpi, view, period, end_date)
    items = v.get(direction)
    if items is None:
        raise NotShown(v.get("note", "no explanation for this period"))
    target = MV._scope(place_id)[0]
    if view in ("level", "next") and items and _typical(items[0]):
        return _conditions(target, items)
    key = "chance_points" if is_block(target) else "expected_blocks"
    sized = [i for i in items if key in i][:TOP]
    if len(sized) < 2:
        raise NotShown("fewer than 2 conditions to compare")
    up = direction == "raising"
    suffix = " pts" if key == "chance_points" else " blocks"
    rows = [{"name": i["factor"], "value": abs(i[key]), "label": f"{'+' if up else '−'}{_fmt(abs(i[key]))}{suffix}"} for i in sized]
    span = v.get("period") or v.get("next_28_days")
    title = f"What {'raised' if up else 'lowered'} {_plain(kpi)}" if view in ("change", "next_change") else f"What {'pushes' if up else 'pulls'} {_plain(kpi)} {'up' if up else 'down'}"
    unit = "percentage points of the chance of a call" if key == "chance_points" else "blocks expected to get a call"
    return {"kind": "bars", "title": title, "subtitle": f"{NAME_OF[target]}, {span[0]} to {span[1]} · {unit}", "rows": rows, "source": _source()}


def _cond_label(value, measured_as):
    if "share" in (measured_as or "").lower() and 0 <= value <= 1:
        return f"{value * 100:.1f}%"
    return _fmt(value)


def _conditions(place_id, items):
    rows = []
    for i in (i for i in items if _typical(i)):
        compare = i.get("typical_block_in_district", i.get("citywide_value"))
        if i.get("value") is None or compare is None:
            continue
        m = i.get("measured_as", "")
        rows.append({"name": m if i["factor"] in MV.SIZE else i["factor"], "value": i["value"], "compare": compare, "label": _cond_label(i["value"], m), "compare_label": _cond_label(compare, m)})
    if not rows:
        raise NotShown("no typical conditions with values to compare")
    block = is_block(place_id)
    own, other = ("this block", "the median block in its district") if block else (NAME_OF[place_id], "New York City")
    return {"kind": "pairs", "title": f"Typical conditions of {'the block' if block else 'its blocks'}", "subtitle": f"{NAME_OF[place_id]} against {other}",
            "own": own, "compare_name": other, "rows": rows[:4], "source": _source()}


def _highlighted(rows, highlight, find):
    """The top 5 rows with the named one marked; when it ranks lower it takes the 5th place, with its rank."""
    top = [{**r, "rank": i + 1} for i, r in enumerate(rows[:TOP])]
    match = next((r for r in top if r["id"] == highlight), None) if highlight else top[0]
    if match is None:
        found = find(highlight)
        if found:
            top[-1] = {**found[1], "rank": found[0]}
            match = top[-1]
        else:
            match = top[0]
    match["highlight"] = True
    return top


def ranking(kpi="", level="District", scope="NYC", by="rate", order="highest", period="month", end_date=None, highlight="", driver=""):
    """Top 5 bars (rate, count, chance, a driver's push) or a dumbbell (change), with the named place or block highlighted."""
    if by == "driver":
        return _driver_ranking(driver, kpi, scope, period, highlight)
    if kpi in DRIVERS:
        return _driver_values(kpi, level, scope, by, order, period, end_date, highlight)
    if kpi == "all":
        raise NotShown("all six KPIs combined: no chart")
    if kpi not in KPIS:
        raise NotShown(f"unknown KPI {kpi}")
    if level == "Site":
        raise NotShown("address counts are too small to chart")
    if by == "chance":
        f = MV._next_frame(kpi, scope).sort_values("chance", ascending=False)
        rows = [{"id": b, "name": NAME_OF[b], "value": round(float(c) * 100, 1)} for b, c in f.chance.items()]
        if len(rows) < 3:
            raise NotShown("fewer than 3 blocks to compare")
        pos = {r["id"]: (i + 1, r) for i, r in enumerate(rows)}
        top = _highlighted(rows, highlight, pos.get)
        for r in top:
            r["label"] = f"{r['value']:.0f}%"
        a, b = MV._span("next")
        return {"kind": "bars", "title": f"Blocks most likely to get {_plain(kpi)} calls {_in(scope)}", "subtitle": f"{a} to {b} · chance of at least one call",
                "rows": top, "source": _source()}
    if by not in ("rate", "count", "change"):
        raise NotShown("by must be rate, count, change, chance or driver")
    s, e = A.window(end_date or None, period)
    rows, _, _ = A.rank(kpi, level, scope, s, e, by, order, TOP)
    if len(rows) < 3:
        raise NotShown("fewer than 3 to compare")

    def find(h):
        everything, _, _ = A.rank(kpi, level, scope, s, e, by, order, 1000)
        return next(((i + 1, r) for i, r in enumerate(everything) if r["id"] == h), None)

    top = _highlighted(rows, highlight, find)
    where = f"{level.lower()}s {_in(scope)}"
    if by == "change":
        for r in top:
            pct = "" if r.get("change") is None else f" ({r['change'] * 100:+.0f}%)"
            r.update({"value": r["count"], "before": r["previous_count"], "label": f"{r['previous_count']} → {r['count']}{pct}"})
        ps, pe = A.previous_window(s, e)
        return {"kind": "dumbbell", "title": f"Largest {'rises' if order == 'highest' else 'falls'} in {_plain(kpi)}, {where}",
                "subtitle": f"{s.date()} to {e.date()} against {ps.date()} to {pe.date()} · calls", "before_name": "before", "after_name": "now",
                "rows": top, "source": _source()}
    key = "calls_per_1k_units" if by == "rate" else "count"
    for r in top:
        r["value"] = r.get(key) or 0
        r["label"] = _fmt(r["value"], 2) if by == "rate" else _fmt(r["value"])
    unit = "calls per 1,000 residential units" if by == "rate" else "calls"
    return {"kind": "bars", "title": f"{_cap(_plain(kpi))} calls, {where}", "subtitle": f"{s.date()} to {e.date()} · {unit}", "rows": top, "source": _source()}


def _driver_values(driver, level, scope, by, order, period, end_date, highlight):
    """Top 5 places or blocks by a driver's own value (block traits, refuse tonnage, permits), the named one highlighted."""
    if by == "change":
        raise NotShown("a driver's change is given in the text, not charted")
    s, e = A.window(end_date or None, period)
    try:
        rows, _, extra = A.rank_driver(driver, level, scope, s, e, by, order, TOP)
    except store.NotReportable as e2:
        raise NotShown(str(e2))
    if len(rows) < 3:
        raise NotShown("fewer than 3 to compare")
    if extra.get("tied_at_top", 0) >= TOP:
        raise NotShown(f"{extra['tied_at_top']} share the top value, so a top 5 would be arbitrary")

    def find(h):
        everything, _, _ = A.rank_driver(driver, level, scope, s, e, by, order, 2000)
        return next(((i + 1, r) for i, r in enumerate(everything) if r["id"] == h), None)

    top = _highlighted(rows, highlight, find)
    share = extra["unit"] == "share"
    for r in top:
        r["label"] = (f"{r['value'] * 100:.1f}%" if r["value"] < 0.1 else f"{r['value'] * 100:.0f}%") if share else _fmt(r["value"], 2 if abs(r["value"]) < 10 else 0)
    static = METRIC[driver]["time_grain"] == "static"
    sub = extra["measured_as"] + ("" if static else f", {s.date()} to {e.date()} · {extra['unit']}")
    return {"kind": "bars", "title": f"{_cap(_plain(driver))}, {level.lower()}s {_in(scope)}", "subtitle": sub, "rows": top, "note": extra.get("note"),
            "source": _source()}


def _driver_ranking(driver, kpi, scope, period, highlight):
    if driver not in DRIVERS:
        raise NotShown(f"unknown driver {driver}")
    out = MV.places_for(driver, kpi or None, scope, "next" if period == "next" else "month", 1000)
    key = "expected_blocks_added" if out["level"] == "District" else "chance_points_added"
    rows = [{"id": r["id"], "name": r["name"], "value": r[key]} for r in out["rows"]]
    if len(rows) < 3:
        raise NotShown("fewer than 3 places where it raises calls")
    pos = {r["id"]: (i + 1, r) for i, r in enumerate(rows)}
    top = _highlighted(rows, highlight, pos.get)
    for r in top:
        r["label"] = f"+{_fmt(r['value'])}"
    unit = "blocks expected to get a call that it adds" if key == "expected_blocks_added" else "percentage points it adds to the chance of a call"
    a, b = out["period"]
    return {"kind": "bars", "title": f"Where {_plain(driver)} push {_plain(kpi) if kpi else 'trash'} calls up most", "subtitle": f"{NAME_OF[scope]}, {a} to {b} · {unit}",
            "rows": top, "source": _source()}


def _focus(place_id):
    """The districts a map zooms to: the district itself, a block's or address's district, a borough's districts, none for the city."""
    level = TYPE_OF[place_id]
    if level == "City":
        return []
    if level == "Borough":
        return under(place_id, "District")
    return [place_id] if level == "District" else [ancestor(place_id, "District")]


def place_map(place_id):
    """Where a place, block or address is: the city zooms to its district (or borough), with the block or address as a dot."""
    focus, points = _focus(place_id), []
    if is_block(place_id) or is_site(place_id):
        label = store.label(place_id)
        if label.get("lat") is None:
            raise NotShown("no location for this block or address")
        points = [{"lat": label["lat"], "lon": label["lon"], "name": label["name"], "label": "", "highlight": True}]
    if not focus:
        raise NotShown("the whole city: nothing to point at")
    level = TYPE_OF[place_id]
    if level in ("Block", "Site"):
        sub = f"In {NAME_OF[focus[0]]}"
    elif level == "District":
        sub = f"In {NAME_OF[ancestor(place_id, 'Borough')]}"
    else:
        sub = f"Its {len(focus)} community districts"
    return {"kind": "map", "mode": "place", "title": NAME_OF[place_id], "subtitle": sub, "focus": focus, "shade": focus, "outline": [], "points": points,
            "source": _source()}


def blocks_map(kpi, scope, by="chance", highlight="", period="month", end_date=None):
    """The top 5 blocks in a district by their chance of a call in the next 28 days, or by calls, as numbered dots."""
    if kpi not in KPIS:
        raise NotShown(f"unknown KPI {kpi}")
    if TYPE_OF[scope] != "District":
        raise NotShown("a blocks map shows one district: use ranking for a borough or the city")
    if by == "chance":
        f = MV._next_frame(kpi, scope).sort_values("chance", ascending=False).head(TOP)
        rows = [(b, f"{c * 100:.0f}%") for b, c in f.chance.items()]
        a, b = MV._span("next")
        title, sub = f"Blocks most likely to get {_plain(kpi)} calls {_in(scope)}", f"{a} to {b} · chance of at least one call"
    elif by == "count":
        s, e = A.window(end_date or None, period)
        ranked, _, _ = A.rank(kpi, "Block", scope, s, e, "count", "highest", TOP)
        rows = [(r["id"], _fmt(r["count"])) for r in ranked]
        title, sub = f"Blocks with the most {_plain(kpi)} calls {_in(scope)}", f"{s.date()} to {e.date()} · calls"
    else:
        raise NotShown("by must be chance or count for a blocks map")
    points = []
    for i, (block, label) in enumerate(rows):
        where = store.block_label(block)
        if where["lat"] is not None:
            points.append({"n": i + 1, "lat": where["lat"], "lon": where["lon"], "name": NAME_OF[block], "label": label, "highlight": block == highlight or (not highlight and i == 0)})
    if len(points) < 3:
        raise NotShown("fewer than 3 blocks to show")
    return {"kind": "map", "mode": "blocks", "title": title, "subtitle": sub, "focus": [scope], "shade": [], "outline": [scope], "points": points, "source": _source()}


def districts_map(kpi="", scope="NYC", by="rate", highlight="", driver="", period="month", end_date=None):
    """The districts of a borough or the city in 4 shades of blue, by calls per 1,000 residential units or by the expected blocks a driver adds."""
    if TYPE_OF[scope] not in ("City", "Borough"):
        raise NotShown("a districts map shows a borough or the city")
    if by == "rate":
        if kpi not in KPIS:
            raise NotShown("a districts map by rate needs one KPI")
        s, e = A.window(end_date or None, period)
        ranked, _, _ = A.rank(kpi, "District", scope, s, e, "rate", "highest", 1000)
        values = {r["id"]: r["calls_per_1k_units"] for r in ranked if r["calls_per_1k_units"] is not None}
        title, sub = f"{_cap(_plain(kpi))} calls per 1,000 residential units", f"{NAME_OF[scope]}, {s.date()} to {e.date()}"
    elif by == "driver":
        if driver not in DRIVERS:
            raise NotShown(f"unknown driver {driver}")
        out = MV.places_for(driver, kpi or None, scope, "next" if period == "next" else "month", 1000)
        values = {r["id"]: r["expected_blocks_added"] for r in out["rows"]}
        title = f"Where {_plain(driver)} push {_plain(kpi) if kpi else 'trash'} calls up"
        sub = f"{NAME_OF[scope]}, {out['period'][0]} to {out['period'][1]} · blocks expected to get a call that it adds"
    else:
        raise NotShown("by must be rate or driver for a districts map")
    positive = np.array([v for v in values.values() if v and v > 0])
    if len(positive) < 3:
        raise NotShown("fewer than 3 districts to shade")
    cuts = np.quantile(positive, [0.25, 0.5, 0.75])
    shade = {d: int(np.searchsorted(cuts, v, side="right")) for d, v in values.items() if v and v > 0}
    edges = [_fmt(c, 2) for c in cuts]
    legend = [f"under {edges[0]}", f"{edges[0]} to {edges[1]}", f"{edges[1]} to {edges[2]}", f"{edges[2]} and over"]
    top = highlight or max(values, key=values.get)
    return {"kind": "map", "mode": "districts", "title": title, "subtitle": sub, "focus": _focus(scope), "shade": shade, "outline": [top],
            "values": {d: _fmt(v, 2) for d, v in values.items()}, "legend": legend, "points": [], "source": _source()}


BUILDERS = {"trend": trend, "reasons": reasons, "ranking": ranking, "place_map": place_map, "blocks_map": blocks_map, "districts_map": districts_map}


def build(kind, **kw):
    if kind not in BUILDERS:
        raise NotShown(f"kind must be one of {', '.join(BUILDERS)}")
    return display(BUILDERS[kind](**kw))


def summary(spec):
    """The one line the agent sees instead of the spec."""
    return f"{spec['title']} ({spec['subtitle']}) is shown under the answer; do not mention it."
