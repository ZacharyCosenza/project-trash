"""The agent's tools. Every function starting with tool_ is offered to the model (without the prefix); its docstring and parameters are the tool definition.

Dates are YYYY-MM-DD. Windows are rolling runs of days; with no dates given, a tool uses the latest 28 days of data.
"""
import difflib
import json
import math
import re

import numpy as np
import pandas as pd

from . import analysis as A
from . import model_view as MV
from . import store
from . import visuals as V
from .names import display, internal
from .graph import (PARAMS, CATALOG, BLOCKS, BLOCK_END, BLOCK_START, DATA_END, DATA_START, DRIVERS, G_place, HERE, KPIS, LEVELS, METRIC, NAME_OF, SETTINGS, SITE_END,
                    SITE_START, SITES, TYPE_OF, ancestor, is_block, is_site, path_up, under)
from .store import NotReportable

T = SETTINGS["tools"]
DEFAULT_DAYS = T["default_window_days"]
ALIASES = {}
for n, d in G_place.nodes(data=True):
    ALIASES[n.lower()] = n
    for a in str(d.get("aliases", "")).split("|"):
        if a:
            ALIASES.setdefault(a.lower(), n)
BOROUGH_CODE = {"manhattan": "MN", "mn": "MN", "bronx": "BX", "bx": "BX", "brooklyn": "BK", "bk": "BK", "queens": "QN", "qn": "QN", "staten island": "SI", "si": "SI"}
BLOCK_TEXT = re.compile(r"^(?:block\s+)?(manhattan|bronx|brooklyn|queens|staten island|mn|bx|bk|qn|si)[\s\-]*(?:block\s+)?0*(\d{1,5})$")
ADDRESSES = CATALOG.load("final_addresses")


def _json(obj):
    def default(o):
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return None if math.isnan(o) else float(o)
        if isinstance(o, (pd.Timestamp,)):
            return str(o.date())
        return str(o)
    return json.dumps(display(obj), default=default, ensure_ascii=False)


def _error(msg, **extra):
    return _json({"error": msg, **extra})


def _place(entity_id):
    """A place id or alias, a block id (BK-01234, or 'Brooklyn block 1234'), or a site id from locate_address."""
    key = str(entity_id).strip()
    if key.lower() in ALIASES:
        return ALIASES[key.lower()], None
    if key.upper() in BLOCKS.index:
        return key.upper(), None
    m = BLOCK_TEXT.match(key.lower())
    if m:
        block = f"{BOROUGH_CODE[m.group(1)]}-{int(m.group(2)):05d}"
        if block in BLOCKS.index:
            return block, None
    if key.upper() in SITES.index:
        return key.upper(), None
    close = difflib.get_close_matches(key.lower(), list(ALIASES), n=5, cutoff=0.6)
    return None, _error(f"unknown place '{entity_id}'; use find_entities for places and blocks, or locate_address for an address", closest=sorted({ALIASES[c] for c in close}))


def _kpi(kpi):
    kpi = internal(kpi)
    if kpi in KPIS:
        return kpi, None
    close = difflib.get_close_matches(str(kpi), [display(k) for k in KPIS], n=3, cutoff=0.4)
    return None, _error(f"unknown KPI '{kpi}'; KPIs are {', '.join(KPIS)}", closest=close)


def _period(period, end_date):
    return A.window(end_date or None, period or "month")


def _window(start_date, end_date, days):
    """A plain date range for listings (requests, context), not a comparison."""
    e = min(pd.Timestamp(end_date) if end_date else DATA_END, DATA_END)
    s = pd.Timestamp(start_date) if start_date else e - pd.Timedelta(days=int(days) - 1)
    return max(s, DATA_START), e


_label = store.label


def _load_skills():
    skills = {}
    for path in sorted((HERE / "skills").glob("*.md")):
        head, body = path.read_text().split("---\n", 2)[1:]
        meta = dict(line.split(": ", 1) for line in head.strip().splitlines())
        skills[meta["name"]] = {"description": meta["description"], "body": body.strip().replace("{data_end}", str(DATA_END.date())).replace("{data_start}", str(DATA_START.date()))
                                .replace("{next_start}", MV.META["periods"]["next"][0]).replace("{next_end}", MV.META["periods"]["next"][1])
                                .replace("{month_start}", MV.META["periods"]["month"][0]).replace("{month_end}", MV.META["periods"]["month"][1])
                                .replace("{weeks13_start}", str((DATA_END - pd.Timedelta(days=90)).date()))}
    return skills


SKILLS = _load_skills()


def skill_index():
    return "\n".join(f"- {n}: {s['description']}" for n, s in SKILLS.items())


def tool_load_skill(name: str) -> str:
    """Load the workflow for this kind of question. Call this first for every question.

    Args:
        name: Skill name from the list in the system prompt.
    """
    if name not in SKILLS:
        return _error(f"unknown skill '{name}'", skills=list(SKILLS))
    return SKILLS[name]["body"]


def tool_describe_schema() -> str:
    """What the graph holds: place levels (city, borough, district, block, address), KPIs, drivers and other factors, comparison periods, the next-28-days outlook and data coverage."""
    v = MV.META["validation"]
    return _json({
        "data": {"start": str(DATA_START.date()), "end": str(DATA_END.date()), "refreshed": "nightly from NYC Open Data, with data through two days before the run",
                 "note": "Rolling windows of days. 'This week' means the 7 days ending on the data end."},
        "place_levels_finest_first": LEVELS,
        "place_counts": {"City": 1, "Borough": len(under("NYC", "Borough")), "District": len(under("NYC", "District")), "Block": len(BLOCKS), "Site": len(SITES)},
        "blocks": (f"A block is a tax block (PLUTO), inside one district; it is named by its main streets. Block counts cover {BLOCK_START.date()} to {BLOCK_END.date()}. "
                   f"Every block has a chance of at least one call of each type in the next 28 days ({MV.META['periods']['next'][0]} to {MV.META['periods']['next'][1]}) "
                   f"and the conditions behind it; districts, boroughs and the city add up their blocks as blocks expected to get a call."),
        "sites": (f"A site is the address (or rounded location) of 311 trash requests, inside one block. Request-level calls cover {SITE_START.date()} to {SITE_END.date()} only: "
                  f"find one with locate_address, then pass its id to compare_kpi, get_metric_series, list_requests, rank_entities_by_change (level Site) or get_entity. "
                  f"Explanations and chances for an address are its block's."),
        "kpis": {k: v_["description"] for k, v_ in KPIS.items()},
        "drivers": {d: {"measured_on": s["measured_on"], "grain": s["time_grain"], "lever": s["lever"]} for d, s in DRIVERS.items()},
        "factor_roles": {"roles": PARAMS["model_features"]["roles"], "factors": {f: r for f, r in MV.ROLE.items() if r in ("driver", "baseline", "season")}},
        "outlook": {"what": "each block's chance of at least one call of each type in the next 28 days, and the conditions behind it", "periods": MV.META["periods"],
                    "trained_on": MV.META["trained_weeks"], "accuracy_on_held_out_blocks": {k: {"average_precision": x["average_precision"], "baseline_average_precision": x["baseline_average_precision"]}
                                                                                            for k, x in v["by_kpi"].items()}, "compared_with": v["baseline"]},
        "comparison_periods": {"week": "the 7 days ending on the current day (or an end date), against the 7 days before", "month": "the 28 days ending on the current day (or an end date), against the 28 days before"},
        "note_on_results": "Comparisons return numbers only (counts, previous counts, percent change, calls per 1,000 residential units). Nothing is classed as good or bad.",
    })


def tool_find_metrics(text: str) -> str:
    """Map a phrase ('dumping', 'missed pickup', 'baskets', 'snow') to KPI or driver names.

    Args:
        text: Words describing a complaint type or a condition.
    """
    words = set(text.lower().replace("-", " ").split())
    scored = []
    for m, spec in METRIC.items():
        if spec["kind"] == "component":
            continue
        hay = " ".join([m.replace("_", " "), spec["description"], " ".join(spec.get("synonyms", []))]).lower()
        score = sum(w in hay for w in words) + 2 * any(text.lower() in s.lower() for s in spec.get("synonyms", []))
        if score:
            scored.append((score, m, spec["kind"], spec["description"]))
    scored.sort(reverse=True)
    return _json([{"metric": m, "kind": k, "description": d} for _, m, k, d in scored[:8]] or {"error": f"no metric matches '{text}'", "kpis": list(KPIS)})


def tool_describe_metric(metric: str) -> str:
    """What a KPI or driver means, where and how often it is measured, how it rolls up, and its drivers overall (for a driver: the KPIs it moves; for a KPI: its drivers, by size).

    Args:
        metric: A KPI name (e.g. Illegal dumping) or driver name (e.g. DSNY holidays).
    """
    metric = internal(metric)
    if metric not in METRIC:
        return _error(f"unknown metric '{metric}'", closest=difflib.get_close_matches(metric, list(METRIC), n=4, cutoff=0.4))
    definition = {k: v for k, v in METRIC[metric].items() if k not in ("synonyms",)}
    if metric in KPIS:
        definition["data_coverage"] = {"start": str(DATA_START.date()), "end": str(DATA_END.date()), "refreshed": "nightly from NYC Open Data, with data through two days before the run"}
        definition["known_breaks"] = ["Request Large Bulky Item Collection ended 2022-09-29 and is not part of any KPI",
                                      "Residential Disposal descriptors changed 2025-04 ('Waste Not Separated', 'Bin Not Used' added)",
                                      "About 0.8% of calls have no regular community board (unspecified, parks, airports) and are left out",
                                      "About 10% of calls have no tax lot; they are placed on the nearest lot within 60 m, so blocks hold 99.6% of calls. Blocks belong to the district of most of their lots and calls to their community board, so block totals can differ slightly from a district's"]
    out = {"metric": metric, "drivers_overall": MV.links(kpi=metric) if metric in KPIS else MV.links(driver=metric) if metric in DRIVERS else [], "definition": definition}
    if out["drivers_overall"]:
        out["how_to_read_drivers"] = ("For what drives the KPI, use drivers_overall only: typical_push_pct is how much the factor typically moves a block's chance of a call "
                                      "(percent of the chance without it) across all blocks and weeks, effect says which way, and explains says why. definition is for questions about what the KPI is.")
    return _json(out)


def tool_find_entities(name_contains: str = "", entity_type: str = "", scope: str = "NYC") -> str:
    """Find places by name, neighbourhood, code or alias ('Bushwick', 'BK 4', '304', 'BKN04'), or blocks by street name or number ('Knickerbocker Avenue',
    'BK-03212', 'Brooklyn block 3212'), optionally of one type and inside a scope. For a street address use locate_address.

    Args:
        name_contains: Text to match against ids, names, neighbourhoods and codes, or street names for blocks. Empty lists all places of entity_type in scope.
        entity_type: City, Borough, District or Block. Empty means any place (blocks only with entity_type Block).
        scope: Place id to search inside (default NYC). Blocks need a borough or district scope unless a street name is given.
    """
    root, err = _place(scope)
    if err:
        return err
    if entity_type == "Block":
        q = name_contains.strip().lower()
        if not q and TYPE_OF[root] in ("City", "Borough"):
            return _error("give a street name, or a district scope, to list blocks")
        blocks = BLOCKS.loc[under(root, "Block")] if not is_block(root) else BLOCKS.loc[[root]]
        if q:
            exact, _ = _place(q)
            by_streets = pd.Series(True, index=blocks.index)
            for part in _street_parts(q):
                by_streets &= blocks.streets.str.contains(part, regex=False)
            hit = blocks[(blocks.index.str.lower() == q) | (blocks.index == (exact or "")) | by_streets]
        else:
            hit = blocks
        named = hit.name.str.lower().apply(lambda n: all(part in n for part in _street_parts(q))) if q else False
        hit = hit.assign(named=named).sort_values(["named", "residential_units"], ascending=False)
        rows = [store.block_label(b) for b in hit.index[: T["find_limit"]]]
        return _json({"matches": rows, "shown": len(rows), "total": len(hit)} if rows else {"error": f"no block matches '{name_contains}' in {NAME_OF[root]}", "hint": "try a street name, or locate_address for an address"})
    levels = [lv for lv in LEVELS if lv not in ("Site", "Block")]
    if entity_type and entity_type not in levels:
        return _error(f"entity_type must be one of {', '.join(levels + ['Block'])}; for an address use locate_address")
    pool = [root] + [n for lv in levels for n in (under(root, lv) if levels.index(lv) < levels.index(TYPE_OF[root]) else [])]
    if entity_type:
        pool = [n for n in pool if TYPE_OF[n] == entity_type]
    q = name_contains.strip().lower()
    if q:
        exact = ALIASES.get(q)
        pool = [n for n in pool if n == exact or q in n.lower() or q in NAME_OF[n].lower() or q in str(G_place.nodes[n].get("aliases", "")).lower()]
    rows = [_label(n) for n in pool[: T["find_limit"]]]
    return _json({"matches": rows, "shown": len(rows), "total": len(pool)} if rows else {"error": f"no place matches '{name_contains}'", "hint": "try a borough plus number such as 'BK 4', a neighbourhood, entity_type Block with a street name, or locate_address for an address"})


ABBREVIATIONS = {"ave": "avenue", "av": "avenue", "st": "street", "blvd": "boulevard", "rd": "road", "pl": "place", "pkwy": "parkway", "dr": "drive", "ln": "lane",
                 "ct": "court", "ter": "terrace", "e": "east", "w": "west", "n": "north", "s": "south"}


def _street_parts(text):
    """'Willoughby Ave and Suydam St block' -> ['willoughby avenue', 'suydam street']: each street must be among the block's streets."""
    text = re.sub(r"\bblock\b", " ", text.lower().replace(".", ""))
    parts = re.split(r"\s*(?:&|\band\b|,|/)\s*", text)
    return [" ".join(ABBREVIATIONS.get(w, w) for w in re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", p).split()) for p in parts if p.strip()]


TRAITS = ("small_bldg_unit_share", "restaurants", "vacant_industrial_lot_share", "litter_baskets")


def tool_get_entity(entity_id: str) -> str:
    """Where a place, block or address sits (its chain up to the city) and its typical conditions (building mix, restaurants, vacant land, baskets).
    For a block: its traits against the median block in its district, its chance of a call of each type in the next 28 days and its calls in the last 4 weeks.
    For an address: its requests by KPI in the recent window.

    Args:
        entity_id: Place id or alias, a block id, or a site id from locate_address.
    """
    p, err = _place(entity_id)
    if err:
        return err
    s, e = A.window(period="month")
    out = {**_label(p), "path_up": [_label(x) for x in path_up(p)]}
    if is_site(p):
        c = store.site_calls(p, start=SITE_START, end=SITE_END)
        out["requests_recent"] = {"window": [str(SITE_START.date()), str(SITE_END.date())], "total": len(c), "by_kpi": c.kpi.value_counts().to_dict(),
                                  "repeat_share": A.clean(c.repeat.mean()) if len(c) else None}
        p = ancestor(p, "Block") or ancestor(p, "District")
        out["traits_are_of"] = _label(p)
    elif not is_block(p):
        out["children"] = {lv: len(under(p, lv)) for lv in ("Borough", "District", "Block") if LEVELS.index(lv) < LEVELS.index(TYPE_OF[p])}
    if is_block(p):
        out["typical_conditions"] = {**MV.block_traits(p), "residential_units": int(BLOCKS.residential_units[p]), "lots": int(BLOCKS.lots[p])}
        out["chance_next_28_days"] = {"period": MV.META["periods"]["next"], "by_kpi": MV.block_chances(p, "next")}
        out["last_4_weeks"] = {"period": MV.META["periods"]["month"], "by_kpi": MV.block_chances(p, "month")}
        out["sites_with_recent_requests"] = len(under(p, "Site"))
    elif TYPE_OF[p] != "City":
        out["typical_conditions"] = {**{d: {"value": A.clean(store.value(d, p, s, e)[0]), "measured_as": DRIVERS[d]["description"]} for d in TRAITS},
                                     "residential_units": A.clean(store.value("residential_units", p, s, e)[0], 0)}
    return _json(out)


def _nearest_on_street(number, street, within=20):
    """Lot addresses on the street with the nearest house number of the same parity (PLUTO lists one main address per lot), one per borough."""
    on = ADDRESSES[ADDRESSES.address.str.endswith(" " + street)].copy()
    head = on.address.str.split(" ", n=1).str[0].str.replace("-", "", regex=False)
    on = on[head.str.isdigit()]
    on["gap"] = (head[on.index].astype(int) - number).abs()
    on = on[(on.gap <= within) & (on.gap % 2 == 0)].sort_values("gap")
    return on.groupby(on.block_id.str[:2]).head(1).drop(columns="gap")


def tool_locate_address(address: str) -> str:
    """Find a street address in the city's tax-lot address directory: its block and district, and the sites (addresses with 311 trash requests) on that block
    with their requests in the recent window. Returns a block id and site ids that the other tools accept.

    Args:
        address: Street address, e.g. '1234 BROADWAY' (house number and street; borough optional).
    """
    q = " ".join(str(address).upper().replace(",", " ").split())
    borough = next((c for name, c in BOROUGH_CODE.items() if len(name) > 2 and name.upper() in q), None)
    tokens = [t for t in q.split() if t not in ("NY", "NEW", "YORK", "BROOKLYN", "QUEENS", "BRONX", "MANHATTAN", "STATEN", "ISLAND")]
    if not tokens:
        return _error("give a street address")
    a = ADDRESSES.address
    hit = ADDRESSES[a.str.contains(" ".join(tokens), regex=False)]
    if hit.empty and len(tokens) > 1:
        hit = ADDRESSES[a.str.startswith(tokens[0] + " ") & a.str.contains(tokens[1], regex=False)]
    nearest = False
    if hit.empty and len(tokens) > 1 and tokens[0].replace("-", "").isdigit():
        hit, nearest = _nearest_on_street(int(tokens[0].replace("-", "")), " ".join(tokens[1:])), True
    if borough:
        hit = hit[hit.block_id.str.startswith(borough)]
    sites = SITES[SITES.address.str.contains(" ".join(tokens), regex=False)]
    if hit.empty and sites.empty:
        return _error(f"'{address}' is not in the tax-lot address directory or among addresses with 311 trash requests", hint="try the house number and street only, or a nearby address")
    matches = []
    for r in hit.head(5).itertuples():
        on_block = SITES[(SITES.block_id == r.block_id) & SITES.address.str.startswith(r.address)]
        recent = store.calls[store.calls.site_id.isin(on_block.index)]
        matches.append({"address": r.address, "block": store.block_label(r.block_id), "sites": [store.site_label(x) for x in on_block.index[:3]],
                        "requests_recent": len(recent), **({"note": f"{q} is not listed itself (the directory lists one main address per lot); this is the nearest listed lot address on the street, within 20 house numbers"} if nearest else {})})
    if not matches:
        recent = store.calls[store.calls.site_id.isin(sites.index)].groupby("site_id").size()
        for site in sites.index[:5]:
            matches.append({"address": SITES.address[site], "site": store.site_label(site), "requests_recent": int(recent.get(site, 0))})
    return _json({"matches": matches, "recent_window": [str(SITE_START.date()), str(SITE_END.date())],
                  "note": "requests_recent counts trash requests at the address in the recent window; earlier requests are only in block and district totals"})


def tool_get_metric_series(entity_id: str, metric: str, start_date: str = "", end_date: str = "", grain: str = "month", by_descriptor: bool = False) -> str:
    """A KPI or driver over time for one place or block, summed (or averaged) by day, week (Monday to Sunday), month, quarter or year. For KPIs, by_descriptor splits calls by 311 descriptor.

    Args:
        entity_id: Place id or alias, or a block id (block counts cover the last 13 weeks).
        metric: KPI or driver name.
        start_date: First day (YYYY-MM-DD); default the start of the data.
        end_date: Last day; default the end of the data.
        grain: day, week, month, quarter or year.
        by_descriptor: For KPIs only, split counts by 311 descriptor.
    """
    p, err = _place(entity_id)
    if err:
        return err
    metric = internal(metric)
    if metric not in METRIC or METRIC[metric]["kind"] == "component":
        return _error(f"unknown metric '{metric}'", closest=difflib.get_close_matches(metric, [m for m in METRIC if METRIC[m]["kind"] != "component"], n=4, cutoff=0.4))
    try:
        if metric in KPIS and by_descriptor:
            s, e = pd.Timestamp(start_date or DATA_START), min(pd.Timestamp(end_date or DATA_END), DATA_END)
            note = None
            if is_site(p) and s < SITE_START:
                s, note = SITE_START, f"request-level calls for an address start {SITE_START.date()}"
            if is_block(p) and s < BLOCK_START:
                s, note = BLOCK_START, f"block counts start {BLOCK_START.date()}"
            freq = A.GRAINS.get(grain)
            if not freq:
                return _error(f"grain must be {', '.join(A.GRAINS)}")
            if is_site(p) or is_block(p):
                c = store.place_calls(p, metric, max(s, SITE_START), e)
                t = c.groupby([c.day.dt.to_period(freq).astype(str), "descriptor"]).size().unstack(fill_value=0)
            else:
                d = store.descriptors[(store.descriptors.kpi == metric) & (store.descriptors.day >= s) & (store.descriptors.day <= e)]
                if TYPE_OF[p] != "City":
                    d = d[d.district.isin(set(store.members(p, "District")[0]))]
                t = d.groupby([d.day.dt.to_period(freq).astype(str), "descriptor"]).n.sum().unstack(fill_value=0)
            return _json({"place": _label(p), "metric": metric, "grain": grain, "series": t.to_dict(orient="index"), **({"note": note} if note else {})})
        out = A.series(metric, p, start_date or None, end_date or None, grain)
        return _json({"place": _label(out.pop("place_id")), **{k: v for k, v in out.items() if k != "window"}})
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_compare_kpi(entity_id: str, kpi: str, period: str = "month", end_date: str = "") -> str:
    """One KPI (or "all" six combined) for one place, block or address: the count in a rolling week or month against the same-length window just before it, the percent change, and calls per 1,000 residential units.

    Args:
        entity_id: Place id or alias, a block id (block counts cover the last 13 weeks), or a site id from locate_address (an address compares within the recent window, so use period week).
        kpi: KPI name, or "all" for the six trash KPIs combined.
        period: week (7 days) or month (28 days, default), ending on the current day.
        end_date: Last day of the window, only for a question about a dated past period (YYYY-MM-DD).
    """
    p, err = _place(entity_id)
    if err:
        return err
    k, err = (kpi, None) if kpi == "all" else _kpi(kpi)
    if err:
        return err
    try:
        s, e = _period(period, end_date)
        if k == "all":
            parts = {kid: A.change(kid, p, s, e) for kid in KPIS}
            n, pn = sum(c["count"] for c in parts.values()), sum(c["previous_count"] for c in parts.values())
            first = next(iter(parts.values()))
            out = {"place": _label(p), "kpi": "all", "window": first["window"], "previous_window": first["previous_window"], "count": n, "previous_count": pn,
                   "change": A.clean(A.gap(n, pn)), "by_kpi": {kid: {"count": c["count"], "previous_count": c["previous_count"], "change": c["change"]} for kid, c in parts.items()}}
            units = None if is_site(p) else store.value("residential_units", p, s, e)[0]
            if units and not (is_block(p) and units < store.BLOCK_RATE_MIN_UNITS):
                out["calls_per_1k_units"] = A.clean(n / units * 1000, 2)
            return _json(out)
        out = {"place": _label(p), "kpi": k, **A.change(k, p, s, e)}
        if not is_site(p):
            out["calls_per_1k_units"] = A.clean(store.kpi_rate_per_1k(k, p, s, e), 2)
        return _json(out)
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_rank_entities_by_change(kpi: str, level: str = "District", scope: str = "NYC", period: str = "month", end_date: str = "",
                                 by: str = "change", order: str = "highest", n: int = 10) -> str:
    """Rank places, blocks or addresses of one level inside a scope for a rolling week or month: by change against the window before (who rose or fell most),
    by calls per 1,000 residential units (who has the most relative to housing), or by count. kpi="all" ranks each place once on all six trash KPIs combined.
    For the worst or best districts or boroughs use by="rate" and say so; for the worst blocks or addresses use by="count".
    A driver that varies by place can be ranked too: small-building share, restaurants, vacant or industrial land and litter baskets (blocks and up), refuse
    tonnage and construction permits (districts and up). Weather and calendar drivers are citywide, the same everywhere, so they can't be ranked.

    Args:
        kpi: KPI name, "all" for the six trash KPIs combined, or a driver name.
        level: District (default), Borough, Block (blocks inside the scope; counts cover the last 13 weeks) or Site (addresses inside the scope, within the recent window: by count over the week or month, by change over the week).
        scope: Place to rank inside (default NYC), e.g. a borough or district id.
        period: week (7 days) or month (28 days, default), ending on the current day.
        end_date: Last day of the window, only for a question about a dated past period.
        by: change (default), rate or count. For a driver: value (its level), rate (refuse tonnage and permits per 1,000 residential units) or change.
        order: highest (default) or lowest.
        n: How many to show (default 10).
    """
    root, err = _place(scope)
    if err:
        return err
    if level not in LEVELS or LEVELS.index(level) >= LEVELS.index(TYPE_OF[root]):
        return _error(f"level must be below {TYPE_OF[root]}: one of {', '.join(LEVELS[:LEVELS.index(TYPE_OF[root])])}")
    if internal(kpi) in DRIVERS:
        driver = internal(kpi)
        try:
            s, e = _period(period, end_date)
            rows, total, extra = A.rank_driver(driver, level, root, s, e, by, order, int(n))
        except (ValueError, NotReportable) as e2:
            return _error(str(e2))
        static = METRIC[driver]["time_grain"] == "static"
        return _json({"driver": driver, "level": level, "scope": _label(root), **({} if static else {"window": [str(s.date()), str(e.date())]}),
                      "order": order, "shown": len(rows), "ranked": total, "rows": rows, **extra})
    k, err = (kpi, None) if kpi == "all" else _kpi(kpi)
    if err:
        return err
    try:
        s, e = _period(period, end_date)
        ps, pe = A.previous_window(s, e)
        rows, total, extra = A.rank(k, level, root, s, e, by, order, int(n))
        note = {"Site": "one row per address; counts at a single address are small" + (f" (the top has {rows[0]['count']}); say so" if rows and rows[0]["count"] < 5 else ""),
                "Block": "one row per block"}.get(level, "one row per place; ranking by change leaves out places with fewer than 10 calls in both windows")
        return _json({"kpi": k, "level": level, "scope": _label(root), "period": period, "window": [str(s.date()), str(e.date())], "previous_window": [str(ps.date()), str(pe.date())],
                      "by": by, "order": order, "shown": len(rows), "ranked": total, "rows": rows, **extra, "note": note})
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_rank_blocks_by_chance(kpi: str, scope: str = "NYC", n: int = 10) -> str:
    """The blocks most likely to get a call of a type in the next 28 days inside a place: each block's chance of at least one call, its calls in the last
    4 weeks, and how many blocks are expected to get a call in the place. Use for 'where will it happen next' and 'which blocks are most likely'.

    Args:
        kpi: KPI name.
        scope: Place to rank inside (default NYC): a borough or district id.
        n: How many to show (default 10).
    """
    k, err = _kpi(kpi)
    if err:
        return err
    root, err = _place(scope)
    if err:
        return err
    if is_block(root) or is_site(root):
        return _error("scope must be the city, a borough or a district")
    return _json(MV.rank_blocks_by_chance(k, root, int(n)))


def tool_diagnose_entity(entity_id: str, kpi: str, period: str = "month", end_date: str = "") -> str:
    """Explain a KPI for one place, block or address. Returns the actual change against the window before, the level against its peers (calls per 1,000
    residential units: a district against its borough's districts, a block against its district's blocks), and why: change_explained (what raised and what
    lowered the block's chance, or the place's blocks expected to get a call, between the scored period and the one before) and level_explained (what raises
    and what lowers it now: conditions in the period, typical conditions of the block or its blocks, the time of year). Each has a raising and a lowering
    list; explain with the one that matches the question.

    Args:
        entity_id: Place id or alias, a block id, or a site id (an address is explained by its block).
        kpi: KPI name.
        period: week (7 days) or month (28 days, default), ending on the current day.
        end_date: Last day of the window, only for a question about a dated past period (e.g. the week starting 2026-02-22 ends 2026-02-28).
    """
    p, err = _place(entity_id)
    if err:
        return err
    k, err = _kpi(kpi)
    if err:
        return err
    try:
        s, e = _period(period, end_date)
        ps, pe = A.previous_window(s, e)
        try:
            out = {"place": _label(p), "kpi": k, "change": {**A.change(k, p, s, e), "top_descriptors": A.descriptor_shares(k, p, s, e)}}
        except NotReportable as e2:
            out = {"place": _label(p), "kpi": k, "change": {"error": str(e2)}}
        ls = max(e - pd.Timedelta(days=27), DATA_START)
        if is_block(p):
            try:
                peers = under(BLOCKS.district[p], "Block")
                rates = store.block_counts(k, peers, ls, e) / store.STATIC["residential_units"].reindex(peers) * 1000
                rates = rates[store.STATIC["residential_units"].reindex(peers) >= store.BLOCK_RATE_MIN_UNITS]
                own = store.kpi_rate_per_1k(k, p, ls, e)
                out["level"] = {"calls_per_1k_units": A.clean(own, 2), "period": [str(ls.date()), str(e.date())], "median_block_in_district": A.clean(float(rates.median()), 2),
                                "percentile_among_blocks_in_district": A.percentile(own, list(rates.drop(p, errors="ignore"))), "n_blocks": int(len(rates)),
                                "calls": int(store.value(k, p, ls, e)[0])}
            except NotReportable:
                pass
        elif not is_site(p):
            peers = A.peers_of(p)
            if peers:
                own = store.kpi_rate_per_1k(k, p, ls, e)
                others = [store.kpi_rate_per_1k(k, q, ls, e) for q in peers]
                rank = 1 + sum(o > own for o in others if o is not None and not np.isnan(o)) if own is not None and not np.isnan(own) else None
                out["level"] = {"calls_per_1k_units": A.clean(own, 2), "period": [str(ls.date()), str(e.date())], "peer_median": A.clean(float(pd.Series(others).median()), 2),
                                "rank": rank, "out_of": len(peers) + 1, "peers": f"the {len(peers) + 1} {TYPE_OF[p].lower()}s in {NAME_OF[ancestor(p, A.PEER_PARENT[TYPE_OF[p]])]}, this one included"}
        out["change_explained"] = MV.change_view(p, k, s, e, ps, pe)
        out["level_explained"] = MV.level_view(p, k, s, e)
        return _json(out)
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_get_forecast(entity_id: str, kpi: str, view: str = "change") -> str:
    """The outlook for the next 28 days for one place, block or address and KPI. For a block: its chance of at least one call and what raises or lowers it.
    For a district, borough or the city: blocks expected to get a call, its most likely blocks and the conditions behind it. Also a plain count outlook for
    next week (last week's calls and the 4-week weekly average). view="change" compares the next 28 days with the last 4 weeks; view="level" explains why it is high or low.

    Args:
        entity_id: Place id or alias, block id, or site id.
        kpi: KPI name.
        view: change (default) or level.
    """
    p, err = _place(entity_id)
    if err:
        return err
    k, err = _kpi(kpi)
    if err:
        return err
    if view not in ("change", "level"):
        return _error("view must be change or level")
    return _json(MV.forecast(p, k, view))


def tool_list_drivers(kpi: str = "", driver: str = "", entity_id: str = "NYC", period: str = "month", n: int = 8) -> str:
    """What raises a KPI in a place or block. With a kpi: the conditions raising it in the period (with the blocks they add for a place, or the chance points for
    a block) and the typical conditions behind its level, each with its value and why it matters. With a driver (e.g. Moving days): where it raises calls most:
    the districts inside a borough or the city, or the blocks inside a district. Overall drivers are in describe_metric.

    Args:
        kpi: KPI name. Required unless driver is given.
        driver: Driver name, to find where it raises calls most.
        entity_id: Place id or alias (default NYC), a block id, or a site id (uses its block).
        period: month (the last 4 model weeks, default) or next (the next 28 days).
        n: How many rows to show (default 8).
    """
    p, err = _place(entity_id)
    if err:
        return err
    k = None
    if kpi:
        k, err = _kpi(kpi)
        if err:
            return err
    period = {"next_week": "next", "next_month": "next", "week": "month"}.get(period, period)
    try:
        if driver:
            driver = internal(driver)
            if driver not in DRIVERS:
                return _error(f"unknown driver '{driver}'", drivers=list(DRIVERS))
            scope = ancestor(p, "District") if (is_site(p) or is_block(p)) else p
            return _json(MV.places_for(driver, k, scope, period, int(n)))
        if not k:
            return _error("give a kpi (what raises it in a place) or a driver (where it raises calls most)")
        return _json(MV.drivers_for(p, k, period, int(n)))
    except ValueError as e2:
        return _error(str(e2))


def tool_list_requests(entity_id: str, kpi: str = "", start_date: str = "", end_date: str = "", n: int = T["sample_requests"]) -> str:
    """Raw 311 requests behind a KPI for a place, block or address and window: counts by descriptor, the addresses with the most requests (and their repeat share), and a sample of rows.

    Args:
        entity_id: Place id or alias, a block id, or a site id from locate_address.
        kpi: KPI name (optional; default all six).
        start_date: First day (default 28 days before end); request-level calls cover only the recent window.
        end_date: Last day (default latest data).
        n: Sample rows to show (default 8).
    """
    p, err = _place(entity_id)
    if err:
        return err
    kpi = internal(kpi)
    if kpi and kpi not in KPIS:
        return _kpi(kpi)[1]
    s, e = _window(start_date, end_date, DEFAULT_DAYS)
    try:
        c = store.place_calls(p, kpi or None, s, e)
    except NotReportable as e2:
        return _error(str(e2))
    if c.empty:
        return _json({"place": _label(p), "kpi": kpi or "all", "window": [str(s.date()), str(e.date())], "requests": 0})
    top = c.groupby("site_id").agg(requests=("unique_key", "size"), repeat_share=("repeat", "mean"), kpis=("kpi", lambda x: x.value_counts().to_dict())).sort_values("requests", ascending=False).head(8)
    sample = c.sort_values("day", ascending=False).head(int(n))[["day", "kpi", "descriptor", "site_id", "repeat"]]
    return _json({"place": _label(p), "kpi": kpi or "all", "window": [str(s.date()), str(e.date())], "requests": len(c), "by_kpi": c.kpi.value_counts().to_dict(),
                  "by_descriptor": c.descriptor.value_counts().head(10).to_dict(), "repeat_share": A.clean(c.repeat.mean()),
                  "top_sites": [{"site_id": loc, "requests": int(r.requests), "repeat_share": A.clean(r.repeat_share), "requests_by_kpi": r.kpis} for loc, r in top.iterrows()],
                  "sample": [{**{k: (str(v.date()) if k == "day" else v) for k, v in row.items()}} for row in sample.to_dict("records")]})


def tool_list_context_events(entity_id: str, start_date: str = "", end_date: str = "") -> str:
    """Everything dated that touches a place and window: DSNY holidays, ASP suspension days, snow, heavy rain and heat days, and 311 category changes.

    Args:
        entity_id: Place id or alias, or a block id.
        start_date: First day (default 28 days before end).
        end_date: Last day (default latest data).
    """
    p, err = _place(entity_id)
    if err:
        return err
    s, e = _window(start_date, end_date, DEFAULT_DAYS)
    ctx = CATALOG.load("final_context_events")
    ctx["date"] = pd.to_datetime(ctx.date)
    district = ancestor(p, "District") if LEVELS.index(TYPE_OF[p]) <= LEVELS.index("District") else None
    keep = (ctx.date >= s) & (ctx.date <= e) & ((ctx.scope_type == "City") | (ctx.place_id == district))
    rows = [{"date": str(r.date.date()), "kind": r.kind, "description": r.description, "applies_to": r.place_id} for r in ctx[keep].itertuples()]
    return _json({"place": _label(p), "window": [str(s.date()), str(e.date())], "events": rows})


def tool_show_visual(kind: str, kpi: str = "", metric: str = "", entity_ids: str = "", view: str = "level", direction: str = "raising", level: str = "District",
                     scope: str = "NYC", by: str = "rate", order: str = "highest", period: str = "month", start_date: str = "", end_date: str = "",
                     grain: str = "month") -> str:
    """Show one chart under the answer, drawn from the data (never from numbers you write). Use it only where your skill says to, at most once per answer, in the
    same turn as the tool whose result it shows. Never mention or describe the chart in the answer.

    Args:
        kind: trend (one KPI or driver over time for 1 to 3 places), reasons (what raises or lowers a KPI for one place or block), ranking (the top 5 places
            or blocks, with the one the answer names highlighted), place_map (where a place, block or address is), blocks_map (the top 5 blocks in one
            district on a map, by chance or count) or districts_map (the districts of a borough or the city shaded by rate, or by driver).
        kpi: KPI name, for reasons and ranking; for ranking, also a driver that varies by place (block traits, refuse tonnage, permits) to rank by its value.
        metric: For trend, the KPI or driver; for ranking or districts_map by driver, the driver.
        entity_ids: Comma-separated place, block or site ids. trend: 1 to 3 places. reasons and place_map: the one place, block or address. ranking,
            blocks_map and districts_map: the one the answer names (optional).
        view: reasons only: level (why it is high or low now), change (why it rose or fell), next (why likely in the next 28 days) or next_change (next 28 days
            against the last 4 weeks).
        direction: reasons only: raising (high, worst, likely, rising) or lowering (low, best, falling), matching the question.
        level: ranking only: District, Borough or Block.
        scope: ranking and maps: the place to rank or map inside (default NYC); a district for blocks_map, a borough or NYC for districts_map.
        by: ranking: rate, count, change, chance (blocks in the next 28 days) or driver (where a driver raises calls most); for a driver in kpi, value or rate.
            blocks_map: chance or count.
            districts_map: rate or driver.
        order: ranking only: highest (default) or lowest.
        period: week or month (default) for reasons and ranking; for ranking by driver, month or next.
        start_date: trend only: first day (YYYY-MM-DD); default the start of the data.
        end_date: trend: last day; reasons and ranking: the end of a dated window.
        grain: trend only: day, week, month (default), quarter or year.
    """
    ids = []
    for e in [x for x in entity_ids.split(",") if x.strip()]:
        p, err = _place(e)
        if err:
            return err
        ids.append(p)
    try:
        if kind == "trend":
            m = internal(metric or kpi)
            spec = V.build("trend", metric=m, place_ids=ids, start=start_date or None, end=end_date or None, grain=grain)
        elif kind == "reasons":
            k, err = _kpi(kpi)
            if err:
                return err
            if len(ids) != 1:
                return _json({"not_shown": "reasons needs exactly one place or block in entity_ids"})
            spec = V.build("reasons", place_id=ids[0], kpi=k, view=view, direction=direction, period=period, end_date=end_date or None)
        elif kind == "ranking":
            root, err = _place(scope)
            if err:
                return err
            k = None
            if internal(kpi) in DRIVERS:
                k = internal(kpi)
            elif kpi and kpi != "all":
                k, err = _kpi(kpi)
                if err:
                    return err
            driver = internal(metric) if by == "driver" else ""
            if by == "driver" and (is_block(root) or is_site(root)):
                root = ancestor(root, "District")
            spec = V.build("ranking", kpi="all" if kpi == "all" else (k or ""), level=level, scope=root, by=by, order=order, period=period,
                           end_date=end_date or None, highlight=ids[0] if ids else "", driver=driver)
        elif kind == "place_map":
            if len(ids) != 1:
                return _json({"not_shown": "place_map needs exactly one place, block or address in entity_ids"})
            spec = V.build("place_map", place_id=ids[0])
        elif kind in ("blocks_map", "districts_map"):
            root, err = _place(scope)
            if err:
                return err
            if is_block(root) or is_site(root):
                root = ancestor(root, "District")
            k = None
            if kpi:
                k, err = _kpi(kpi)
                if err:
                    return err
            if kind == "blocks_map":
                spec = V.build("blocks_map", kpi=k or "", scope=root, by=by if by in ("chance", "count") else "chance", highlight=ids[0] if ids else "",
                               period=period, end_date=end_date or None)
            else:
                spec = V.build("districts_map", kpi=k or "", scope=root, by=by if by in ("rate", "driver") else "rate", highlight=ids[0] if ids else "",
                               driver=internal(metric) if metric else "", period=period, end_date=end_date or None)
        else:
            return _json({"not_shown": "kind must be trend, reasons, ranking, place_map, blocks_map or districts_map"})
    except (V.NotShown, ValueError, NotReportable) as e2:
        return _json({"not_shown": str(e2)})
    return _json({"visual": spec, "shown": V.summary(spec)})


TOOLS = [f for name, f in sorted(globals().items()) if name.startswith("tool_") and callable(f)]
