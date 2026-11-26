"""The model layer: looks up the nightly block scores and place roll-ups (final layer).

Each block has, for each call type and period (previous_month and month: the last two runs of 4 model weeks, Monday to Sunday;
next: the 28 days from the week after the data), its chance of at least one call and, for each shown factor, its contribution to that
chance (chance points: the chance minus the chance without the factor) and whether the business rules surface it. A district,
borough or the city adds up its blocks: expected blocks with a call (the sum of chances) and, per factor, the expected blocks it adds
or removes. Each factor has a role: driver (a condition in the period), baseline (a typical condition of the block) or season.
"""
import numpy as np
import pandas as pd

from . import store
from .graph import (BLOCKS, BLOCK_OF_IDX, CATALOG, DATA_END, DRIVERS, FEATURE_MAP, G_links, PARAMS, SETTINGS, SHOWN, TYPE_OF, NAME_OF, ancestor, is_block, is_site, under)

META = CATALOG.load("final_meta")
PERIODS = {p: (pd.Timestamp(a), pd.Timestamp(b)) for p, (a, b) in META["periods"].items()}
ROLE = FEATURE_MAP.groupby("factor", sort=False).role.first().to_dict()
DEFINITION = FEATURE_MAP.set_index("feature").definition.to_dict()
KIND = {"driver": "condition in the period", "baseline": "typical condition of the block", "season": "time of year"}
PLACE_KIND = {"driver": "condition in the period", "baseline": "typical condition of its blocks", "season": "time of year"}
EXPLAINS = {**{d: spec.get("explains", "") for d, spec in DRIVERS.items()}, **{g: spec.get("explains", "") for g, spec in PARAMS["model_features"]["groups"].items()}}
RULES = PARAMS["driver_rules"]["rules"]
VALUE = {f: r["value"] for f, r in RULES.items()}
DIRECTION = {f: r["direction"] for f, r in RULES.items() if r.get("direction") is not None}
T = SETTINGS["tools"]
VIEW = {("month", None): "level_month", ("next", None): "level_next", ("month", "previous_month"): "change_month", ("next", "month"): "change_next"}

scores = CATALOG.load("final_block_scores")
scores["block_id"] = BLOCK_OF_IDX.reindex(scores.block_idx).values
scores["district"] = BLOCKS.district.reindex(scores.block_id).values
scores = scores.set_index(["period", "kpi", "block_id"]).sort_index()
place_scores = CATALOG.load("final_place_scores").set_index(["place_id", "kpi", "period"]).sort_index()
place_explain = CATALOG.load("final_place_explain")
_one = scores.xs(("next", scores.index.get_level_values("kpi")[0]), level=["period", "kpi"])
DISTRICT_MEDIAN = {f: _one.groupby("district")[f"v_{v}"].median() for f, v in VALUE.items() if ROLE.get(f) == "baseline"}
del _one
SIZE = [f for f, r in ROLE.items() if r == "baseline" and f not in VALUE]
DISTRICT_MEDIAN_UNITS = BLOCKS.groupby("district").residential_units.median()
READ_BLOCK = ("raising: what raises the block's chance of at least one call in the 28 days; lowering: what lowers it, largest first. chance_points is how many "
              "percentage points the condition moves the chance; a typical condition of the block is compared with the median block in its district and is "
              "why its chance is higher or lower than for other blocks, never a change. Explain only with the list that matches the question.")
READ_PLACE = ("raising and lowering: what adds or removes expected blocks with a call in the place over the 28 days (expected_blocks: the sum over its blocks "
              "of how much the condition moves each block's chance), largest first. Typical conditions of its blocks are why its level is higher or lower, never "
              "a change, so they carry no size. Explain only with the list that matches the question.")


def clean(x, digits=3):
    return None if x is None or (isinstance(x, (float, np.floating)) and (np.isnan(x) or np.isinf(x))) else round(float(x), digits)


def _plain(kpi):
    return kpi.removeprefix("tgt_")


def _goes_up(factor, value):
    d = DIRECTION[factor]
    if isinstance(d, dict):
        return (value <= d["up_until"]) if "up_until" in d else (value >= d["up_from"])
    return d == "up"


def _span(period):
    a, b = PERIODS[period]
    return [str(a.date()), str(b.date())]


def period_for(s, e):
    """The scored period that a chat window falls in: the one with the most days in common, if that covers at least a week (or the whole window)."""
    best, days = None, 0
    for p, (a, b) in PERIODS.items():
        overlap = (min(e, b) - max(s, a)).days + 1
        if overlap > days:
            best, days = p, overlap
    return best if days >= min(7, (e - s).days + 1) else None


def _no_model(s, e):
    return {"note": f"factor explanations cover the scored periods only: {', '.join(f'{p} {a} to {b}' for p, (a, b) in META['periods'].items())}; "
                    f"for {s.date()} to {e.date()} use the counts and list_context_events"}


def _hide_size(items, key):
    """Typical conditions are named with their values only, in order of importance: no size, so they never read as adding calls."""
    return [{k: v for k, v in i.items() if not (k in (key, "blocks_pushed") and i["kind"] in (KIND["baseline"], PLACE_KIND["baseline"]))} for i in items]


def _split(items, key, top=None):
    items = [i for i in items if i[key]]
    raising = sorted((i for i in items if i[key] > 0), key=lambda i: -i[key])
    lowering = sorted((i for i in items if i[key] < 0), key=lambda i: i[key])
    return {"raising": _hide_size(raising[:top] if top else raising, key), "lowering": _hide_size(lowering[:top] if top else lowering, key)}


# ---------- blocks ----------
def _block_row(block_id, kpi, period):
    return scores.loc[(period, _plain(kpi), block_id)]


def _block_items(block_id, kpi, now, before=None, top=6):
    row = _block_row(block_id, kpi, now)
    prev = _block_row(block_id, kpi, before) if before else None
    items = []
    for f in SHOWN:
        c, s = float(row[f"c_{f}"]), bool(row[f"s_{f}"])
        if prev is None:
            if not s:
                continue
            effect = c
        else:
            if ROLE[f] == "baseline":
                continue
            effect = c - float(prev[f"c_{f}"])
            keep = s or bool(prev[f"s_{f}"])
            if f in DIRECTION:
                keep = s and (effect > 0) == _goes_up(f, float(row[f"v_{VALUE[f]}"]))
            if not keep:
                continue
        item = {"factor": f, "kind": KIND[ROLE[f]], "chance_points": clean(effect * 100, 2)}
        if f in VALUE:
            item["value"] = clean(row[f"v_{VALUE[f]}"])
            item["measured_as"] = DEFINITION.get(VALUE[f], "")
            if prev is not None:
                item["value_before"] = clean(prev[f"v_{VALUE[f]}"])
                if item["value"] is not None and item["value_before"] is not None and item["value"] != item["value_before"]:
                    item["value_change"] = f"{'higher' if item['value'] > item['value_before'] else 'lower'} than before ({item['value']} against {item['value_before']})"
            elif ROLE[f] == "baseline":
                item["typical_block_in_district"] = clean(DISTRICT_MEDIAN[f].get(BLOCKS.district[block_id]))
        elif f in SIZE and prev is None:
            item["value"] = int(BLOCKS.residential_units[block_id])
            item["measured_as"] = "Residential units on the block"
            item["typical_block_in_district"] = clean(DISTRICT_MEDIAN_UNITS.get(BLOCKS.district[block_id]), 0)
        item["explains"] = EXPLAINS.get(f, "")
        items.append(item)
    return _split(items, "chance_points", top)


def _calls(kpi, block_ids, period="month"):
    """Calls per block in a past period from the block counts (all calls placed on the block, as the other tools count them)."""
    return store.block_counts(f"tgt_{_plain(kpi)}", block_ids, *PERIODS[period])


def block_chances(block_id, period="next"):
    """The block's chance of at least one call of each type in the period, and (past periods) its calls."""
    out = {}
    for k in sorted(scores.index.get_level_values("kpi").unique()):
        r = scores.loc[(period, k, block_id)]
        out[f"tgt_{k}"] = {"chance_pct": clean(r.chance * 100, 1), **({} if period == "next" else {"calls": int(_calls(k, [block_id], period).iloc[0])})}
    return out


def block_traits(block_id):
    """The block's typical conditions as the explanations measure them, with the median block in its district."""
    row = scores.loc[("next", scores.index.get_level_values("kpi")[0], block_id)]
    return {f: {"value": clean(row[f"v_{VALUE[f]}"]), "typical_block_in_district": clean(DISTRICT_MEDIAN[f].get(BLOCKS.district[block_id])),
                "measured_as": DEFINITION.get(VALUE[f], "")} for f in DISTRICT_MEDIAN}


# ---------- places ----------
def _place_items(place_id, kpi, view, top=6):
    e = place_explain[(place_explain.place_id == place_id) & (place_explain.kpi == _plain(kpi)) & (place_explain.view == view)]
    items = []
    for r in e.itertuples():
        if abs(r.expected_blocks) < T["min_expected_blocks"]:
            continue
        item = {"factor": r.factor, "kind": PLACE_KIND[ROLE[r.factor]], "expected_blocks": clean(r.expected_blocks, 1),
                "blocks_pushed": int(r.blocks_up if r.expected_blocks > 0 else r.blocks_down)}
        if ROLE[r.factor] == "baseline" and r.factor in DRIVERS:
            s, e_ = PERIODS["month"]
            item["value"] = clean(store.value(r.factor, place_id, s, e_)[0])
            item["citywide_value"] = clean(store.value(r.factor, "NYC", s, e_)[0])
            item["measured_as"] = DRIVERS[r.factor]["description"]
        elif r.factor in VALUE and ROLE[r.factor] == "driver" and DRIVERS[r.factor]["measured_on"] == "City":
            period = "next" if view.endswith("next") else "month"
            item["value"] = clean(scores.loc[(period, _plain(kpi))][f"v_{VALUE[r.factor]}"].iloc[0])
            item["measured_as"] = DEFINITION.get(VALUE[r.factor], "")
        item["explains"] = EXPLAINS.get(r.factor, "")
        items.append(item)
    return _split(items, "expected_blocks", top)


def _place_counts(place_id, kpi, period):
    key = (place_id, _plain(kpi), period)
    if key not in place_scores.index:
        return {}
    r = place_scores.loc[key]
    out = {"blocks": int(r.n_blocks), "blocks_expected_to_get_a_call": clean(r.expected_blocks, 0)}
    if period != "next":
        out["blocks_that_got_a_call"] = int(r.blocks_with_call)
    return out


def _label(entity_id):
    return store.label(entity_id)


def _scope(entity_id):
    """A site is explained by its block (or district when it has none)."""
    if is_site(entity_id):
        b = ancestor(entity_id, "Block")
        return (b, f"an address is explained by its block, {NAME_OF[b]}") if b else (ancestor(entity_id, "District"), "an address with no block is explained by its district")
    return entity_id, None


def level_view(entity_id, kpi, s, e, top=6):
    """Why a block's chance (or a place's expected blocks) is high or low in the scored period the window falls in."""
    entity_id, note = _scope(entity_id)
    period = period_for(s, e)
    if period is None or (not is_block(entity_id) and period == "previous_month"):
        return _no_model(s, e)
    if is_block(entity_id):
        out = {"period": _span(period), **_block_items(entity_id, kpi, period, top=top), "reading": READ_BLOCK}
    else:
        out = {"period": _span(period), **_place_counts(entity_id, kpi, period), **_place_items(entity_id, kpi, VIEW[(period, None)], top), "reading": READ_PLACE}
    return {**out, **({"note": note} if note else {})}


def change_view(entity_id, kpi, s, e, ps, pe, top=6):
    """What raised and what lowered a block's chance (or a place's expected blocks) between the scored period of the window and the one before."""
    entity_id, note = _scope(entity_id)
    now, before = period_for(s, e), period_for(ps, pe)
    if (now, before) not in VIEW or before is None:
        return _no_model(s, e)
    if is_block(entity_id):
        out = {"period": _span(now), "previous_period": _span(before), **_block_items(entity_id, kpi, now, before, top), "reading": READ_BLOCK}
    else:
        out = {"period": _span(now), "previous_period": _span(before), "now": _place_counts(entity_id, kpi, now), "before": _place_counts(entity_id, kpi, before),
               **_place_items(entity_id, kpi, VIEW[(now, before)], top), "reading": READ_PLACE}
    return {**out, **({"note": note} if note else {})}


def _blocks_in(entity_id):
    if is_block(entity_id):
        return [entity_id]
    if TYPE_OF[entity_id] == "District":
        return under(entity_id, "Block")
    return None


def _next_frame(kpi, entity_id):
    f = scores.xs(("next", _plain(kpi)), level=["period", "kpi"])
    if TYPE_OF[entity_id] == "City":
        return f
    if TYPE_OF[entity_id] == "Borough":
        return f[f.district.str[:2] == entity_id]
    return f[f.district == entity_id] if TYPE_OF[entity_id] == "District" else f.loc[[entity_id]]


def rank_blocks_by_chance(kpi, entity_id, n=10):
    """Blocks inside a place by their chance of at least one call of the type in the next 28 days, with their calls in the last 4 weeks."""
    f = _next_frame(kpi, entity_id).sort_values("chance", ascending=False)
    top = f.head(n)
    month = _calls(kpi, top.index)
    rows = [{**store.block_label(b), "chance_next_28_days_pct": clean(r.chance * 100, 1), "calls_last_4_weeks": int(month[b])} for b, r in top.iterrows()]
    return {"kpi": kpi, "scope": _label(entity_id), "next_28_days": _span("next"), "last_4_weeks": _span("month"), "blocks_ranked": len(f),
            "blocks_expected_to_get_a_call": clean(f.chance.sum(), 0), "rows": rows,
            "reading": "chance_next_28_days_pct is the block's chance of at least one call of the type in the next 28 days; blocks_expected_to_get_a_call adds up those chances"}


def naive_outlook(kpi, entity_id):
    """Calls in the last 7 days and the weekly average over the last 28 days: the plain count outlook for next week."""
    e = DATA_END
    try:
        last7 = store.value(kpi, entity_id, e - pd.Timedelta(days=6), e)[0]
        last28 = store.value(kpi, entity_id, e - pd.Timedelta(days=27), e)[0]
    except store.NotReportable:
        return None
    return {"last_7_days_calls": int(last7), "weekly_average_last_28_days": clean(last28 / 4, 1),
            "how_to_read": "a plain count outlook for next week: about the weekly average of the last 4 weeks, not a separate forecast"}


def forecast(entity_id, kpi, view="change", top=6):
    """The next 28 days: a block's chance of at least one call (with why), or a place's blocks expected to get a call, its most likely
    blocks and why; plus the plain count outlook. view change: what is different from the last 4 weeks; view level: why it is high or low."""
    entity_id, note = _scope(entity_id)
    out = {"place": _label(entity_id), "kpi": kpi, "next_28_days": _span("next"), "view": view}
    if is_block(entity_id):
        r = _block_row(entity_id, kpi, "next")
        m = _block_row(entity_id, kpi, "month")
        out.update({"chance_next_28_days_pct": clean(r.chance * 100, 1), "chance_last_4_weeks_pct": clean(m.chance * 100, 1),
                    "calls_last_4_weeks": int(_calls(kpi, [entity_id]).iloc[0]), **_block_items(entity_id, kpi, "next", "month" if view == "change" else None, top), "reading": READ_BLOCK})
    else:
        out.update({**_place_counts(entity_id, kpi, "next"), "last_4_weeks": {"period": _span("month"), **_place_counts(entity_id, kpi, "month")},
                    "most_likely_blocks": rank_blocks_by_chance(kpi, entity_id, T["top_blocks"])["rows"],
                    **_place_items(entity_id, kpi, "change_next" if view == "change" else "level_next", top), "reading": READ_PLACE})
    outlook = naive_outlook(kpi, entity_id)
    if outlook:
        out["count_outlook_next_week"] = outlook
    v = META["validation"]["by_kpi"].get(_plain(kpi))
    if v:
        out["accuracy_on_held_out_blocks"] = {"average_precision": v["average_precision"], "baseline_average_precision": v["baseline_average_precision"],
                                              "compared_with": META["validation"]["baseline"]}
    return {**out, **({"note": note} if note else {})}


def drivers_for(entity_id, kpi, period="month", top=8):
    """What raises a KPI in a block or place for the last 4 weeks (month) or the next 28 days (next): only the raising list."""
    entity_id, note = _scope(entity_id)
    if period not in ("month", "next"):
        raise ValueError("period must be month (the last 4 model weeks) or next (the next 28 days)")
    if is_block(entity_id):
        items = _block_items(entity_id, kpi, period, top=top)
        out = {"place": _label(entity_id), "kpi": kpi, "period": _span(period), "chance_pct": clean(_block_row(entity_id, kpi, period).chance * 100, 1),
               "raising": items["raising"], "reading": READ_BLOCK}
    else:
        items = _place_items(entity_id, kpi, VIEW[(period, None)], top)
        out = {"place": _label(entity_id), "kpi": kpi, "period": _span(period), **_place_counts(entity_id, kpi, period), "raising": items["raising"], "reading": READ_PLACE}
    return {**out, **({"note": note} if note else {})}


def places_for(driver, kpi=None, scope="NYC", period="month", top=10):
    """Where a driver adds the most: districts (scope a borough or the city), ranked by the expected blocks it adds, or blocks inside a district,
    ranked by the chance points it adds. Only where the business rules surface it."""
    kpis = [_plain(kpi)] if kpi else sorted(place_explain.kpi.unique())
    view = VIEW[(period, None)]
    if TYPE_OF[scope] in ("City", "Borough"):
        districts = under(scope, "District")
        e = place_explain[(place_explain.factor == driver) & (place_explain.view == view) & place_explain.kpi.isin(kpis) & place_explain.place_id.isin(districts)]
        e = e[e.expected_blocks > 0]
        g = e.groupby("place_id").agg(expected_blocks=("expected_blocks", "sum"), blocks_pushed=("blocks_up", "sum")).sort_values("expected_blocks", ascending=False)
        g = g[g.expected_blocks >= T["min_expected_blocks"]]
        by_kpi = e.pivot_table(index="place_id", columns="kpi", values="expected_blocks", aggfunc="sum")
        rows = [{"id": d, "name": NAME_OF[d], "expected_blocks_added": clean(r.expected_blocks, 1), "blocks_pushed_up": int(r.blocks_pushed),
                 "by_kpi": {f"tgt_{k}": clean(v, 1) for k, v in by_kpi.loc[d].dropna().sort_values(ascending=False).head(3).items()}} for d, r in g.head(top).iterrows()]
        level, n = "District", len(g)
    else:
        district = scope if TYPE_OF[scope] == "District" else ancestor(scope, "District")
        frames = []
        for k in kpis:
            f = scores.xs((period, k), level=["period", "kpi"])
            f = f[(f.district == district) & f[f"s_{driver}"] & (f[f"c_{driver}"] > 0)]
            frames.append(pd.DataFrame({"chance_points": f[f"c_{driver}"] * 100, "kpi": k}))
        f = pd.concat(frames) if frames else pd.DataFrame(columns=["chance_points", "kpi"])
        g = f.groupby(level=0).chance_points.sum().sort_values(ascending=False)
        rows = [{**store.block_label(b), "chance_points_added": clean(v, 2)} for b, v in g.head(top).items()]
        level, n = "Block", len(g)
    return {"driver": driver, "role": ROLE[driver], "kpi": kpi or "all", "scope": _label(scope), "period": _span(period), "level": level,
            f"{level.lower()}s_pushed_up": n, "rows": rows, "reading": ("expected_blocks_added: blocks the condition adds to the district's expected blocks with a call over the 28 days, "
            "summed over the call types; only where the business rules surface it" if level == "District" else
            "chance_points_added: percentage points the condition adds to the block's chance of a call over the 28 days, summed over the call types"),
            **({"note": "no place has this condition raising calls in the period under the business rules (for example no moving days, or typical weather)"} if not rows else {})}


def _effect_text(factor, direction):
    if direction == "+":
        return f"more {factor} means more calls"
    if direction == "-":
        return f"more {factor} means fewer calls"
    return "varies with the period"


def links(kpi=None, driver=None):
    """The overall links across training weeks: the typical push of each factor on a block's chance, with direction for drivers."""
    rows = []
    for f, k, a in G_links.edges(data=True):
        if (kpi and k != kpi) or (driver and f != driver):
            continue
        rows.append({"factor": f, "role": ROLE[f], "kpi": k, "rank_for_kpi": int(a["rank"]), "typical_push_pct": clean(a["mean_push_pct"], 1),
                     "direction": a["direction"], "effect": _effect_text(f, a["direction"]), "kind": KIND[ROLE[f]], "explains": EXPLAINS.get(f, "")})
    return sorted(rows, key=lambda r: (r["kpi"], r["rank_for_kpi"]))
