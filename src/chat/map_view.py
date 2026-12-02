"""The page's block map: each block's value for a KPI or driver, its colour class, and the card for one block.

Values come from the same functions as the chat tools, so the map and Dumpy agree. A KPI shows a block's calls in the last
recent_days, or its chance of a call in the next 28 days. A block trait shows the block's own value; a driver measured per district
or citywide shows that value on every block it covers. Layers, colours and windows are in parameters_chat.yml (chat.map).
"""
import gzip
import hashlib
import json
from functools import lru_cache

import numpy as np
import pandas as pd

from . import analysis as A
from . import model_view as MV
from . import store
from .graph import BLOCKS, CATALOG, DATA_END, DRIVERS, KPIS, META, METRIC, NAME_OF, SETTINGS, under
from .names import NAME, internal

MAP = SETTINGS["map"]
SHAPES_JSON = CATALOG.load("final_block_shapes")
SHAPES_GZ = gzip.compress(SHAPES_JSON.encode())
SHAPES_VERSION = hashlib.sha256(SHAPES_JSON.encode()).hexdigest()[:12]
BLOCK_IDS = json.loads(SHAPES_JSON)["ids"]
assert set(BLOCK_IDS) <= set(BLOCKS.index), "block outlines name unknown blocks: re-run kedro run"
KPI_LAYERS = list(KPIS) if MAP["kpis"] == "all" else list(MAP["kpis"])
FEATURE_LAYERS = list(MAP["features"])
assert set(KPI_LAYERS) <= set(KPIS) and set(FEATURE_LAYERS) <= set(DRIVERS), "chat.map names an unknown KPI or driver"
assert MAP["default_layer"] in KPI_LAYERS + FEATURE_LAYERS, "chat.map.default_layer is not one of its layers"
assert not [f for f in FEATURE_LAYERS if METRIC[f]["measured_on"] == "City"], "chat.map.features has a citywide feature, which colours every block the same"
assert len(MAP["change_edges"]) + 1 == len(MAP["colors"]), "chat.map.change_edges needs one edge fewer than there are colours"
MODES = ("recent", "change", "next")
LEVEL_WORD = {"District": "per district", "City": "citywide"}


class MapError(ValueError):
    pass


def _cap(text):
    return text[:1].upper() + text[1:]


def _layer(layer):
    layer = internal(layer)
    if layer not in KPI_LAYERS + FEATURE_LAYERS:
        raise MapError(f"unknown layer {layer}")
    return layer


def _recent():
    return DATA_END - pd.Timedelta(days=MAP["recent_days"] - 1), DATA_END


def _unit(spec):
    return {"C": "°C"}.get(spec.get("unit", ""), spec.get("unit", ""))


def _fmt(v, unit=""):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    if unit == "share":
        v = v * 100
        return "0%" if v == 0 else f"{v:.0f}%" if v >= 10 else f"{v:.1f}%"
    if unit == "%":
        return "under 0.01%" if v < 0.005 else f"{v:.0f}%" if v >= 10 else f"{v:.1f}%" if v >= 1 else f"{v:.2f}%"
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.1f}" if abs(v) >= 1 else f"{v:.2f}"


def layers():
    """What the toggle offers, the default, and when the data was refreshed."""
    out = [{"id": k, "name": _cap(NAME[k]), "kind": "kpi"} for k in KPI_LAYERS]
    for f in FEATURE_LAYERS:
        spec = METRIC[f]
        out.append({"id": f, "name": _cap(NAME[f]), "kind": "feature", "static": spec["time_grain"] == "static", "measured_on": spec["measured_on"],
                    "description": spec["description"]})
    return {"layers": out, "groups": MAP["groups"], "default_layer": MAP["default_layer"], "default_mode": MAP["default_mode"], "refreshed_at": META.get("refreshed_at"),
            "data_end": str(DATA_END.date()), "shapes_version": SHAPES_VERSION, "no_data_color": MAP["no_data_color"]}


def _count_classes(v):
    """Recent calls: blue below the call count whose share of blocks is closest to orange_share, orange from it (light orange at that count,
    full orange above), so about the top tenth of blocks is orange whatever the KPI's volume."""
    colors, counts = MAP["colors"], v.fillna(0)
    top = int(counts.max())
    if top == 0:
        return np.zeros(len(v), dtype=int), [{"color": colors[0], "label": "0 on every block"}]
    shares = {c: (counts >= c).mean() for c in range(1, top + 1)}
    t = min(shares, key=lambda c: abs(shares[c] - MAP["orange_share"]))
    cls = np.select([counts.values == 0, counts.values < t, counts.values == t], [0, 1, 3], 4)
    labels = {0: "0", 1: "1" if t == 2 else f"1 to {t - 1}", 3: str(t), 4: str(top) if top == t + 1 else f"{t + 1} or more"}
    return cls, [{"color": colors[c], "label": labels[c]} for c in (0, 1, 3, 4) if (cls == c).any()]


def _word(n):
    return "no change" if n == 0 else f"{'rose' if n > 0 else 'fell'} by {abs(n)}"


def _change_classes(d):
    """Change in calls against the window before, from fell most (blue) through no change to rose most (orange), cut at change_edges."""
    edges = MAP["change_edges"]
    cls = np.searchsorted(edges, d.values, side="right")
    legend = []
    for c in range(len(edges) + 1):
        if not (cls == c).any():
            continue
        a, b = (edges[c - 1] if c else None), (edges[c] - 1 if c < len(edges) else None)
        label = f"{_word(b)} or more" if a is None else f"{_word(a)} or more" if b is None else _word(a) if a == b else f"{_word(a)} to {abs(b)}"
        legend.append({"color": MAP["colors"][c], "label": _cap(label)})
    return cls, legend


def _quantile_classes(v, unit, quantiles):
    """Classes cut at fixed quantiles of the blocks (chance_quantiles), so the colour scale can be skewed toward the top."""
    x = v.dropna()
    cuts = np.unique(np.quantile(x, quantiles))
    cls = np.where(v.isna(), -1, np.searchsorted(cuts, v.fillna(x.min()).values, side="right"))
    return _legend(v, cls, unit)


def _legend(v, cls, unit):
    """Spread the classes in use over the whole colour range and label each with the range of its values."""
    n, colors = len(MAP["colors"]), MAP["colors"]
    used = sorted(set(cls[cls >= 0]))
    spread = dict(zip(used, np.round(np.linspace(0, n - 1, len(used))).astype(int)))
    cls = np.array([spread.get(c, -1) for c in cls])
    legend = []
    for c in sorted(spread.values()):
        members = v.values[cls == c]
        a, b = _fmt(members.min(), unit), _fmt(members.max(), unit)
        legend.append({"color": colors[c], "label": a if a == b else f"{a} to {b}"})
    return cls, legend


def _classes(v, unit):
    """A colour class per block (-1 for no data) and the legend. When most blocks share the lowest value (usually no calls) they get the
    first colour and the rest split the others by quantile; otherwise every class is a quantile. Each legend label is the range of the
    values actually in that class, empty classes are left out, and the classes in use spread over the whole colour range."""
    n, colors = len(MAP["colors"]), MAP["colors"]
    x = v.dropna()
    if x.empty:
        return np.full(len(v), -1), []
    if x.nunique() == 1:
        return np.where(v.isna(), -1, n // 2), [{"color": colors[n // 2], "label": f"{_fmt(x.iloc[0], unit)} on every block"}]
    lo = x.min()
    own = (x == lo).mean() >= MAP["min_share_for_own_class"]
    rest = x[x > lo] if own else x
    k = n - 1 if own else n
    cuts = np.unique(np.quantile(rest, np.linspace(0, 1, k + 1)[1:-1]))
    cuts = cuts[cuts > rest.min()]
    filled = v.fillna(lo).values
    cls = np.searchsorted(cuts, filled, side="left") + (1 if own else 0)
    if own:
        cls = np.where(filled == lo, 0, cls)
    return _legend(v, np.where(v.isna(), -1, np.minimum(cls, n - 1)), unit)


@lru_cache(maxsize=64)
def values(layer, mode="recent"):
    """Every block's value for the layer, aligned with the outlines' ids, as gzipped JSON."""
    layer = _layer(layer)
    note = None
    if layer in KPIS:
        days = MAP["recent_days"]
        if mode == "next":
            v = MV.scores.xs(("next", layer.removeprefix("tgt_")), level=["period", "kpi"]).chance.reindex(BLOCK_IDS) * 100
            article = "an" if NAME[layer][0] in "aeiou" else "a"
            unit, window, title = "%", MV._span("next"), f"Chance of {article} {NAME[layer]} call, next 28 days"
        elif mode == "change":
            s, e = _recent()
            before = store.block_counts(layer, BLOCK_IDS, s - pd.Timedelta(days=days), s - pd.Timedelta(days=1))
            v = store.block_counts(layer, BLOCK_IDS, s, e) - before
            unit, window, title = "change", [str(s.date()), str(e.date())], f"Change in {NAME[layer]} calls, last {days} days against the {days} before"
        else:
            s, e = _recent()
            v = store.block_counts(layer, BLOCK_IDS, s, e)
            unit, window, title = "calls", [str(s.date()), str(e.date())], f"{_cap(NAME[layer])} calls, last {days} days"
    else:
        spec = METRIC[layer]
        unit = _unit(spec)
        if spec["time_grain"] == "static":
            v, window = A.block_driver_values(layer, BLOCK_IDS), None
            note = f"{spec['description']}; blocks with too few {spec['denominator'].replace('_', ' ')} are grey"
        else:
            s, e = _recent()
            window = [str(s.date()), str(e.date())]
            if spec["measured_on"] == "City":
                v = pd.Series(store.value(layer, "NYC", s, e)[0], index=BLOCK_IDS, dtype=float)
            else:
                by_district = {d: store.value(layer, d, s, e)[0] for d in under("NYC", "District")}
                v = BLOCKS.district.reindex(BLOCK_IDS).map(by_district).astype(float)
            note = f"{spec['description']}, measured {LEVEL_WORD[spec['measured_on']]}: every block shows its {'district' if spec['measured_on'] == 'District' else 'city'}'s value"
        title = _cap(NAME[layer])
    if layer in KPIS:
        if mode == "next":
            cls, legend = _quantile_classes(v, unit, MAP["chance_quantiles"])
        elif mode == "change":
            cls, legend = _change_classes(v)
        else:
            cls, legend = _count_classes(v)
    else:
        cls, legend = _classes(v, unit)
    body = {"layer": layer, "mode": mode if layer in KPIS else None, "title": title, "unit": unit, "window": window, "note": note,
            "shapes_version": SHAPES_VERSION, "values": [None if pd.isna(x) else round(float(x), 4) for x in v.values], "classes": [int(c) for c in cls],
            "colors": MAP["colors"], "legend": legend}
    return gzip.compress(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())


def _weeks(metric, place, weeks):
    """The last `weeks` full weeks (Monday to Sunday) of a metric for a place, as (week starts, values)."""
    out = A.series(metric, place, str((DATA_END - pd.Timedelta(days=7 * weeks + 13)).date()), None, "week")
    partial = set(out.get("partial_periods", []))
    full = [(k, v) for k, v in out["series"].items() if k not in partial][-weeks:]
    return [k for k, _ in full], [v for _, v in full]


def block_card(block_id, layer, mode="recent"):
    """A block's card for the layer: weekly calls and the chance of a call for a KPI, a weekly line for a driver that changes over time
    (at the level it is measured on), or the block's value against the median block in its district for a block trait."""
    layer = _layer(layer)
    if block_id not in BLOCKS.index:
        raise MapError(f"unknown block {block_id}")
    b = BLOCKS.loc[block_id]
    out = {"id": block_id, "name": NAME_OF[block_id], "district": NAME_OF[b.district], "residential_units": int(b.residential_units), "layer": layer,
           "layer_name": _cap(NAME[layer])}
    weeks = MAP["card_weeks"]
    if layer in KPIS:
        x, calls = _weeks(layer, block_id, weeks)
        plain = layer.removeprefix("tgt_")
        spans = {p: (pd.Timestamp(a), pd.Timestamp(z)) for p, (a, z) in META["periods"].items()}
        nxt = pd.Timestamp(spans["next"][0])
        future = [str((nxt + pd.Timedelta(weeks=i)).date()) for i in range(4)]
        axis = x + [w for w in future if w not in x]
        chance = []
        for w in axis:
            t = pd.Timestamp(w)
            period = next((p for p, (a, z) in spans.items() if a <= t <= z), None)
            chance.append(None if period is None else round(float(MV.scores.loc[(period, plain, block_id)].chance) * 100, 1))
        out.update({"kind": "kpi", "weeks": axis, "calls": calls + [None] * (len(axis) - len(calls)), "chance": chance, "first_future_week": future[0],
                    "calls_unit": "calls per week", "chance_unit": "chance of at least one call in the 28 days (%)"})
        return out
    spec = METRIC[layer]
    if spec["time_grain"] == "static":
        peers = A.block_driver_values(layer, under(b.district, "Block"))
        own, median = peers.get(block_id), peers.median()
        unit = spec.get("unit", "")
        out.update({"kind": "trait", "description": spec["description"], "unit": unit, "value": None if pd.isna(own) else round(float(own), 4),
                    "median": None if pd.isna(median) else round(float(median), 4), "value_label": _fmt(own, unit) or "not shown (too few to measure)",
                    "median_label": _fmt(median, unit), "compare_name": f"median block in {NAME_OF[b.district]}"})
        return out
    place = b.district if spec["measured_on"] == "District" else "NYC"
    x, vals = _weeks(layer, place, weeks)
    out.update({"kind": "feature", "weeks": x, "values": vals, "unit": _unit(spec), "description": spec["description"],
                "measured_for": NAME_OF[place], "note": f"Measured {LEVEL_WORD[spec['measured_on']]}: these are {NAME_OF[place]}'s values"})
    return out
