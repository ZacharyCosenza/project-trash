"""Load the place hierarchy, blocks, sites, metrics, model links and data windows from conf/ (parameters, and the final layer of the
data catalog), and refuse a setup that disagrees with itself.

Places form a tree, City -> Borough -> District: every place has exactly one parent. Below the districts are tax blocks (the level
the block model scores), and below the blocks are sites: the address (or rounded location) of 311 trash requests. Blocks and sites
are tables, not graph nodes; a site belongs to its block (or to its district when its request had no lot). Metrics are KPIs (the six
311 trash call types), drivers (each a factor of the block model, linked to KPIs by its SHAP values) and components (parts of a
driver ratio, measured on blocks and summed upward).
"""
import json
from pathlib import Path

import networkx as nx
import pandas as pd

from .conf import ROOT, catalog, params

PARAMS = params()
CATALOG = catalog()
SETTINGS = PARAMS["chat"]
METRICS_CONFIG = PARAMS["metrics"]
HERE = Path(__file__).resolve().parent
META = CATALOG.load("final_meta")

# ---------- places and sites ----------
places = CATALOG.load("final_places")
places[["parent_id", "aliases"]] = places[["parent_id", "aliases"]].fillna("")
G_place = nx.DiGraph()
for r in places[["place_id", "type", "name", "parent_id", "aliases"]].to_dict("records"):
    G_place.add_node(r["place_id"], **{k: v for k, v in r.items() if k != "place_id"})
for r in places.to_dict("records"):
    if r["parent_id"]:
        assert r["parent_id"] in G_place, f"{r['place_id']} points at an unknown parent {r['parent_id']}"
        G_place.add_edge(r["place_id"], r["parent_id"])
assert nx.is_directed_acyclic_graph(G_place), "the place hierarchy has a cycle"
roots = [n for n in G_place if G_place.out_degree(n) == 0]
assert roots == ["NYC"], f"the place hierarchy must have one root (NYC), found {roots}"
assert all(G_place.out_degree(n) <= 1 for n in G_place), "a place sits in more than one parent"

G_levels = nx.DiGraph()
for u, v in G_place.edges:
    G_levels.add_edge(G_place.nodes[u]["type"], G_place.nodes[v]["type"])
assert nx.is_directed_acyclic_graph(G_levels), "place types form a cycle"
LEVELS = ["Site", "Block"] + list(nx.topological_sort(G_levels))  # finest first

BLOCKS = CATALOG.load("final_blocks").set_index("block_id")
assert BLOCKS.district.isin(list(G_place)).all(), "blocks point at unknown districts"
BLOCK_OF_IDX = pd.Series(BLOCKS.index, index=BLOCKS.block_idx.values)
SITES = CATALOG.load("final_sites").set_index("site_id")
assert SITES.district.isin(list(G_place)).all(), "sites point at unknown districts"
assert SITES.block_id.dropna().isin(BLOCKS.index).all(), "sites point at unknown blocks"
BLOCKS_OF = {d: sorted(g) for d, g in BLOCKS.groupby("district").groups.items()}
SITES_OF_BLOCK = {b: sorted(g) for b, g in SITES.dropna(subset=["block_id"]).groupby("block_id").groups.items()}
SITES_OF_DISTRICT = {d: sorted(g) for d, g in SITES.groupby("district").groups.items()}
PLACES_UNDER = {n: {lv: sorted(m for m in nx.ancestors(G_place, n) if G_place.nodes[m]["type"] == lv) for lv in set(nx.get_node_attributes(G_place, "type").values())}
                for n in G_place}


class _Lookup(dict):
    """Places by id, falling back to blocks, then sites (so TYPE_OF and NAME_OF work for all three)."""
    def __init__(self, base, block_value, site_value):
        super().__init__(base)
        self.block_value, self.site_value = block_value, site_value

    def __missing__(self, key):
        if key in BLOCKS.index:
            return self.block_value(key)
        if key in SITES.index:
            return self.site_value(key)
        raise KeyError(key)


TYPE_OF = _Lookup({n: d["type"] for n, d in G_place.nodes(data=True)}, lambda b: "Block", lambda s: "Site")
NAME_OF = _Lookup({n: d["name"] for n, d in G_place.nodes(data=True)}, lambda b: f"{BLOCKS.name[b]} block", lambda s: SITES.address[s] or s)


def is_block(entity_id):
    return entity_id in BLOCKS.index


def is_site(entity_id):
    return entity_id not in G_place and entity_id not in BLOCKS.index and entity_id in SITES.index


def _parent(entity_id):
    if is_site(entity_id):
        b = SITES.block_id[entity_id]
        return b if isinstance(b, str) else SITES.district[entity_id]
    if is_block(entity_id):
        return BLOCKS.district[entity_id]
    parents = list(G_place.successors(entity_id))
    return parents[0] if parents else None


def ancestor(entity_id, level):
    """The place, block or site at level that contains entity_id (itself if it is at that level; None if it has none, as for a site with no block)."""
    node = entity_id
    while node is not None and TYPE_OF[node] != level:
        if LEVELS.index(TYPE_OF[node]) > LEVELS.index(level):
            return None
        node = _parent(node)
    return node


def path_up(entity_id):
    out = [entity_id]
    while (p := _parent(out[-1])) is not None:
        out.append(p)
    return out


def nodes_of(level):
    if level == "Block":
        return sorted(BLOCKS.index)
    return sorted(n for n, d in G_place.nodes(data=True) if d["type"] == level)


def under(entity_id, level):
    """All places, blocks or sites of type level inside entity_id."""
    if TYPE_OF[entity_id] == level:
        return [entity_id]
    if LEVELS.index(level) > LEVELS.index(TYPE_OF[entity_id]):
        raise ValueError(f"{level} is above {TYPE_OF[entity_id]}: values roll up, they never split down")
    if level == "Site":
        if is_block(entity_id):
            return SITES_OF_BLOCK.get(entity_id, [])
        return [s for d in under(entity_id, "District") for s in SITES_OF_DISTRICT.get(d, [])]
    if level == "Block":
        return [b for d in under(entity_id, "District") for b in BLOCKS_OF.get(d, [])]
    return PLACES_UNDER[entity_id][level]


# ---------- metrics ----------
KPIS = METRICS_CONFIG["kpis"]
for k, v in KPIS.items():
    for key, val in METRICS_CONFIG["kpi_defaults"].items():
        v.setdefault(key, val)
DRIVERS = METRICS_CONFIG["drivers"]
COMPONENTS = METRICS_CONFIG["components"]
METRIC = {**{k: {**v, "kind": "kpi"} for k, v in KPIS.items()}, **{k: {**v, "kind": "driver"} for k, v in DRIVERS.items()}, **{k: {**v, "kind": "component"} for k, v in COMPONENTS.items()}}
for m, spec in METRIC.items():
    assert spec["measured_on"] in LEVELS, f"{m} is measured on {spec['measured_on']}, which is not a place level"
    assert spec["time_grain"] in ("day", "month", "static"), f"{m} has an unknown time grain {spec['time_grain']}"
    for part in ("numerator", "denominator", "weight"):
        if part in spec:
            assert spec[part] in METRIC, f"{m}: {part} {spec[part]} is not a metric"

# ---------- model links: driver -> KPI, from the block model's SHAP values (nightly kedro run, final layer) ----------
for name in ("final_feature_map", "final_driver_links"):
    assert CATALOG.exists(name), f"{name} is missing: run kedro run (the nightly refresh)"
FEATURE_MAP = CATALOG.load("final_feature_map")
assert FEATURE_MAP.feature.is_unique, "a model feature is mapped to more than one driver or group"
mapped = set(FEATURE_MAP.factor[FEATURE_MAP.factor_type == "driver"])
assert not set(DRIVERS) - mapped, f"drivers with no model feature: {sorted(set(DRIVERS) - mapped)}; map them in parameters_insights.yml (model_features) or remove them from metrics"
assert not mapped - set(DRIVERS), f"model features mapped to unknown drivers: {sorted(mapped - set(DRIVERS))}"
FACTORS = {f: (g.factor_type.iat[0], list(g.feature)) for f, g in FEATURE_MAP.groupby("factor", sort=False)}
GROUPS = {f: g.factor_definition.iat[0] for f, g in FEATURE_MAP[FEATURE_MAP.factor_type == "group"].groupby("factor", sort=False)}
SHOWN = list(dict.fromkeys(FEATURE_MAP.factor[FEATURE_MAP.role.isin(["driver", "baseline", "season"])]))
links = CATALOG.load("final_driver_links")
assert set(links.kpi) <= set(KPIS), f"model links name unknown KPIs: {sorted(set(links.kpi) - set(KPIS))}"
assert set(links.factor) == set(SHOWN), "model links and the feature map disagree: re-run kedro run"
G_links = nx.DiGraph()
for r in links.to_dict("records"):
    G_links.add_edge(r["factor"], r["kpi"], factor_type=r["factor_type"], mean_push_pct=r["mean_push_pct"], mean_abs_chance_points=r["mean_abs_chance_points"],
                     rank=r["rank"], direction=r["direction"] if isinstance(r["direction"], str) else None)
floating = sorted(d for d in DRIVERS if not any(G_links.edges[d, k]["mean_push_pct"] > 0 for k in G_links.successors(d)))
assert not floating, f"drivers the model gives no weight for any KPI (floating): {floating}"
used_components = {DRIVERS[d].get(p) for d in DRIVERS for p in ("numerator", "denominator", "weight")} | {KPIS[k]["rate_denominator"] for k in KPIS}
assert set(COMPONENTS) <= used_components, f"components that feed no driver: {sorted(set(COMPONENTS) - used_components)}"

# ---------- data windows (from the run that wrote the final layer) ----------
DATA_START, DATA_END = (pd.Timestamp(d) for d in META["data_window"])
DAYS = pd.date_range(DATA_START, DATA_END)
SITE_START, SITE_END = (pd.Timestamp(d) for d in META["site_calls_window"])
BLOCK_START, BLOCK_END = (pd.Timestamp(d) for d in META["block_calls_window"])

# District outlines for the page's maps, served by the web app with each district's name.
SHAPES = json.loads(CATALOG.load("final_district_shapes"))
_outlined = {f["properties"]["place_id"] for f in SHAPES["features"]}
assert not set(nodes_of("District")) - _outlined, f"districts with no outline: {sorted(set(nodes_of('District')) - _outlined)}; re-run kedro run"
for f in SHAPES["features"]:
    f["properties"]["name"] = NAME_OF[f["properties"]["place_id"]]
