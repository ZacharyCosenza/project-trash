"""The agent's tools. Every function starting with tool_ is offered to the model (without the prefix); its docstring and parameters are the tool definition.

Dates are YYYY-MM-DD. Windows are rolling runs of days; with no dates given, a tool uses the latest 28 days of data.
"""
import difflib
import json
import math

import numpy as np
import pandas as pd

from . import analysis as A
from . import model_view as MV
from . import store
from .names import display, internal
from .graph import (PARAMS, CATALOG, DATA_END, DATA_START, DRIVERS, G_place, GROUPS, HERE, KPIS, LEVELS, METRIC, NAME_OF, SETTINGS, SITE_END, SITE_START, SITES, TYPE_OF,
                    ancestor, is_site, path_up, under)
from .store import NotReportable

T = SETTINGS["tools"]
DEFAULT_DAYS = T["default_window_days"]
ALIASES = {}
for n, d in G_place.nodes(data=True):
    ALIASES[n.lower()] = n
    for a in str(d.get("aliases", "")).split("|"):
        if a:
            ALIASES.setdefault(a.lower(), n)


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
    """A place id or alias, or a site id from locate_address."""
    key = str(entity_id).strip()
    if key.lower() in ALIASES:
        return ALIASES[key.lower()], None
    if key.upper() in SITES.index:
        return key.upper(), None
    close = difflib.get_close_matches(key.lower(), list(ALIASES), n=5, cutoff=0.6)
    return None, _error(f"unknown place '{entity_id}'; use find_entities for places, or locate_address for an address", closest=sorted({ALIASES[c] for c in close}))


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


def _label(p):
    return store.site_label(p) if is_site(p) else {"id": p, "name": NAME_OF[p], "type": TYPE_OF[p]}


def _load_skills():
    skills = {}
    for path in sorted((HERE / "skills").glob("*.md")):
        head, body = path.read_text().split("---\n", 2)[1:]
        meta = dict(line.split(": ", 1) for line in head.strip().splitlines())
        skills[meta["name"]] = {"description": meta["description"], "body": body.strip().replace("{data_end}", str(DATA_END.date())).replace("{data_start}", str(DATA_START.date()))}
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
    """What the graph holds: place levels, KPIs, drivers and other factors, comparison periods, the forecast week and data coverage."""
    return _json({
        "data": {"start": str(DATA_START.date()), "end": str(DATA_END.date()), "note": "Rolling windows of days; no week grain. 'This week' means the 7 days ending on the data end."},
        "place_levels_finest_first": LEVELS + [],
        "place_counts": {lv: len(under("NYC", lv)) for lv in LEVELS},
        "sites": (f"A site is the address (or rounded location) of 311 trash requests, inside one district. Request-level calls cover "
                  f"{SITE_START.date()} to {SITE_END.date()} only: find a site with locate_address, then pass its id to compare_kpi, get_metric_series, "
                  f"list_requests, rank_entities_by_change (level Site) or get_entity. Driver explanations and forecasts for a site are its district's."),
        "kpis": {k: v["description"] for k, v in KPIS.items()},
        "drivers": {d: {"measured_on": v["measured_on"], "grain": v["time_grain"], "lever": v["lever"]} for d, v in DRIVERS.items()},
        "factor_roles": {"roles": PARAMS["model_features"]["roles"], "factors": MV.ROLE},
        "forecast": {"what": "expected calls per district and KPI for the week after the data, with the drivers behind them", "weeks_covered": MV.META["trained_weeks"],
                     "forecast_week": MV.META["forecast_week"], "error_on_future_weeks": MV.META["validation_nmae"]["temporal"]["model"],
                     "error_of_naive_guesses": {"last_week": MV.META["validation_nmae"]["temporal"]["naive_last_week"], "four_week_mean": MV.META["validation_nmae"]["temporal"]["naive_four_week_mean"]}},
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
    spec = {k: v for k, v in METRIC[metric].items() if k not in ("synonyms",)}
    definition = {**spec}
    if metric in KPIS:
        definition["data_coverage"] = {"start": str(DATA_START.date()), "end": str(DATA_END.date()), "refreshed": "pulled from NYC Open Data once (local copy); no live refresh"}
        definition["known_breaks"] = ["Request Large Bulky Item Collection ended 2022-09-29 and is not part of any KPI",
                                      "Residential Disposal descriptors changed 2025-04 ('Waste Not Separated', 'Bin Not Used' added)",
                                      "About 0.8% of calls have no regular community board (unspecified, parks, airports) and are left out"]
    out = {"metric": metric, "drivers_overall": MV.links(kpi=metric) if metric in KPIS else MV.links(driver=metric) if metric in DRIVERS else [], "definition": definition}
    if out["drivers_overall"]:
        out["how_to_read_drivers"] = ("For what drives the KPI, use drivers_overall only: typical_size_pct is how much the factor typically moves calls across all "
                                      "districts and weeks, effect says which way, and explains says why. definition is for questions about what the KPI is.")
    return _json(out)


def tool_find_entities(name_contains: str = "", entity_type: str = "", scope: str = "NYC") -> str:
    """Find places by name, neighbourhood, code or alias ('Bushwick', 'BK 4', '304', 'BKN04'), optionally of one type and inside a scope.
    For a street address use locate_address.

    Args:
        name_contains: Text to match against ids, names, neighbourhoods and codes. Empty lists all places of entity_type in scope.
        entity_type: City, Borough or District. Empty means any.
        scope: Place id to search inside (default NYC).
    """
    root, err = _place(scope)
    if err:
        return err
    levels = [lv for lv in LEVELS if lv != "Site"]
    if entity_type and entity_type not in levels:
        return _error(f"entity_type must be one of {', '.join(levels)}; for an address use locate_address")
    pool = [root] + [n for lv in levels for n in (under(root, lv) if levels.index(lv) < levels.index(TYPE_OF[root]) else [])]
    if entity_type:
        pool = [n for n in pool if TYPE_OF[n] == entity_type]
    q = name_contains.strip().lower()
    if q:
        exact = ALIASES.get(q)
        pool = [n for n in pool if n == exact or q in n.lower() or q in NAME_OF[n].lower() or q in str(G_place.nodes[n].get("aliases", "")).lower()]
    rows = [_label(n) for n in pool[: T["find_limit"]]]
    return _json({"matches": rows, "shown": len(rows), "total": len(pool)} if rows else {"error": f"no place matches '{name_contains}'", "hint": "try a borough plus number such as 'BK 4', a neighbourhood, or locate_address for an address"})


def tool_get_entity(entity_id: str) -> str:
    """Where a place or site sits (its chain up to the city) and its baseline traits (building mix, restaurants, vacant land, baskets). For a site, also its requests by KPI in the recent window.

    Args:
        entity_id: Place id or alias, or a site id from locate_address.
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
    else:
        out["children"] = {lv: len(under(p, lv)) for lv in LEVELS if lv != "Site" and LEVELS.index(lv) < LEVELS.index(TYPE_OF[p])}
    if TYPE_OF[p] != "City":
        district = ancestor(p, "District") if is_site(p) else p
        vals = {d: A.clean(store.value(d, district, s, e)[0]) for d in ("small_bldg_unit_share", "restaurants", "vacant_industrial_lot_share", "litter_baskets")}
        vals["residential_units"] = A.clean(store.value("residential_units", district, s, e)[0], 0)
        out["baseline_traits"] = {**vals, **({"of_district": district} if district != p else {})}
    return _json(out)


def tool_locate_address(address: str) -> str:
    """Find a street address among the sites with 311 trash requests in the data, with its district and its requests in the recent window.
    Returns site ids to pass to compare_kpi, get_metric_series, list_requests, get_entity or diagnose_entity.

    Args:
        address: Street address, e.g. '1234 BROADWAY' (house number and street; borough optional).
    """
    q = " ".join(str(address).upper().replace(",", " ").split())
    tokens = [t for t in q.split() if t not in ("NY", "NEW", "YORK", "BROOKLYN", "QUEENS", "BRONX", "MANHATTAN", "STATEN", "ISLAND")]
    if not tokens:
        return _error("give a street address")
    a = SITES.address
    hit = SITES[a.str.contains(" ".join(tokens), regex=False)]
    if hit.empty and len(tokens) > 1:
        hit = SITES[a.str.startswith(tokens[0] + " ") & a.str.contains(tokens[1], regex=False)]
    if hit.empty:
        return _error(f"'{address}' is not among addresses with 311 trash requests from {DATA_START.date()} to {DATA_END.date()}", hint="try a nearby address, or ask about its district")
    recent = store.calls[store.calls.site_id.isin(hit.index)].groupby("site_id").size()
    hit = hit.assign(requests_recent=recent.reindex(hit.index).fillna(0).astype(int)).sort_values("requests_recent", ascending=False).head(5)
    matches = [{**store.site_label(site), "district_name": NAME_OF[r.district], "requests_recent": int(r.requests_recent)} for site, r in hit.iterrows()]
    return _json({"matches": matches, "recent_window": [str(SITE_START.date()), str(SITE_END.date())],
                  "note": "requests_recent counts this site's trash requests in the recent window; earlier requests are only in district totals"})


def tool_get_metric_series(entity_id: str, metric: str, start_date: str = "", end_date: str = "", grain: str = "month", by_descriptor: bool = False) -> str:
    """A KPI or driver over time for one place, summed (or averaged) by day, month, quarter or year. For KPIs, by_descriptor splits calls by 311 descriptor.

    Args:
        entity_id: Place id or alias.
        metric: KPI or driver name.
        start_date: First day (YYYY-MM-DD); default the start of the data.
        end_date: Last day; default the end of the data.
        grain: day, month, quarter or year.
        by_descriptor: For KPIs only, split counts by 311 descriptor.
    """
    p, err = _place(entity_id)
    if err:
        return err
    metric = internal(metric)
    note = None
    if is_site(p) and metric not in KPIS:
        p, note = ancestor(p, "District"), f"a site's drivers are its district's: these are {NAME_OF[ancestor(p, 'District')]}'s values"
    if metric not in METRIC or METRIC[metric]["kind"] == "component":
        return _error(f"unknown metric '{metric}'", closest=difflib.get_close_matches(metric, [m for m in METRIC if METRIC[m]["kind"] != "component"], n=4, cutoff=0.4))
    s, e = pd.Timestamp(start_date or DATA_START), min(pd.Timestamp(end_date or DATA_END), DATA_END)
    if is_site(p) and s < SITE_START:
        s, note = SITE_START, f"request-level calls for a site start {SITE_START.date()}"
    freq = {"day": "D", "month": "M", "quarter": "Q", "year": "Y"}.get(grain)
    if not freq:
        return _error("grain must be day, month, quarter or year")
    spec = METRIC[metric]
    try:
        if metric in KPIS and by_descriptor:
            if is_site(p):
                c = store.place_calls(p, metric, s, e)
                t = c.groupby([c.day.dt.to_period(freq).astype(str), "descriptor"]).size().unstack(fill_value=0)
            else:
                d = store.descriptors[(store.descriptors.kpi == metric) & (store.descriptors.day >= s) & (store.descriptors.day <= e)]
                if TYPE_OF[p] != "City":
                    d = d[d.district.isin(set(store.members(p, "District")[0]))]
                t = d.groupby([d.day.dt.to_period(freq).astype(str), "descriptor"]).n.sum().unstack(fill_value=0)
            return _json({"place": _label(p), "metric": metric, "grain": grain, "series": t.to_dict(orient="index"), **({"note": note} if note else {})})
        if spec["time_grain"] == "static":
            return _json({"place": _label(p), "metric": metric, "value": A.clean(store.value(metric, p, s, e)[0]), "note": "static driver: one value for the whole window"})
        if spec["time_grain"] == "month":
            periods = [q for q in pd.period_range(s, e, freq="M")]
            ser = {str(q): A.clean(store.value(metric, p, q.start_time, min(q.end_time.normalize(), e))[0], 2) for q in periods}
            return _json({"place": _label(p), "metric": metric, "grain": "month", "series": ser})
        if metric in KPIS:
            d = store.kpi_daily(metric, p).loc[s:e]
        else:
            d = store.driver_daily(metric, p).loc[s:e]
        how = "mean" if spec.get("rollup") == "mean" or spec.get("time_rollup") == "mean" else "max" if spec.get("time_rollup") == "max" else "sum"
        ser = getattr(d.groupby(d.index.to_period(freq)), how)()
        partial = [str(q) for q in ser.index if q.start_time < s or q.end_time.normalize() > e]
        out = {"place": _label(p), "metric": metric, "grain": grain, "aggregation": how, "series": {str(k): A.clean(v, 2) for k, v in ser.items()}}
        if partial:
            out["partial_periods"] = partial
        if metric in KPIS and spec.get("guidance"):
            out["how_to_read"] = spec["guidance"]
        if note:
            out["note"] = note
        owner = store.members(p, spec["measured_on"])[1]
        if owner != p:
            out["inherited_from"] = owner
        return _json(out)
    except NotReportable as e2:
        return _error(str(e2))


def tool_compare_kpi(entity_id: str, kpi: str, period: str = "month", end_date: str = "") -> str:
    """One KPI (or "all" six combined) for one place: the count in a rolling week or month against the same-length window just before it, the percent change, and calls per 1,000 residential units.

    Args:
        entity_id: Place id or alias, or a site id from locate_address (a site compares within the recent window, so use period week).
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
            if not is_site(p):
                units = store.value("residential_units", p, s, e)[0]
                out["calls_per_1k_units"] = A.clean(n / units * 1000, 2) if units else None
            return _json(out)
        out = {"place": _label(p), "kpi": k, **A.change(k, p, s, e)}
        if not is_site(p):
            out["calls_per_1k_units"] = A.clean(store.kpi_rate_per_1k(k, p, s, e), 2)
        return _json(out)
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_rank_entities_by_change(kpi: str, level: str = "District", scope: str = "NYC", period: str = "month", end_date: str = "",
                                 by: str = "change", order: str = "highest", n: int = 10) -> str:
    """Rank places of one level inside a scope for a rolling week or month: by change against the window before (who rose or fell most),
    by calls per 1,000 residential units (who has the most relative to housing), or by count. kpi="all" ranks each place once on all six trash KPIs combined
    and lists the KPIs that moved most inside it. For "worst" or "best" places, use by="rate" (highest or lowest calls per 1,000 units) and say so.

    Args:
        kpi: KPI name, or "all" for the six trash KPIs combined.
        level: District (default), Borough, or Site (addresses inside the scope, ranked by count or change within the recent window; use period week).
        scope: Place to rank inside (default NYC), e.g. a borough or district id.
        period: week (7 days) or month (28 days, default), ending on the current day.
        end_date: Last day of the window, only for a question about a dated past period.
        by: change (default), rate or count.
        order: highest (default) or lowest.
        n: How many to show (default 10).
    """
    k, err = (kpi, None) if kpi == "all" else _kpi(kpi)
    if err:
        return err
    root, err = _place(scope)
    if err:
        return err
    if level not in LEVELS or LEVELS.index(level) >= LEVELS.index(TYPE_OF[root]):
        return _error(f"level must be below {TYPE_OF[root]}: one of {', '.join(LEVELS[:LEVELS.index(TYPE_OF[root])])}")
    try:
        s, e = _period(period, end_date)
        ps, pe = A.previous_window(s, e)
        rows, total, extra = A.rank(k, level, root, s, e, by, order, int(n))
        return _json({"kpi": k, "level": level, "scope": _label(root), "period": period, "window": [str(s.date()), str(e.date())], "previous_window": [str(ps.date()), str(pe.date())],
                      "by": by, "order": order, "shown": len(rows), "ranked": total, "rows": rows, **extra,
                      "note": ("one row per address; counts at a single address are small" + (f" (the top has {rows[0]['count']}); say so" if rows and rows[0]["count"] < 5 else "")
                               if level == "Site" else "one row per place; ranking by change leaves out places with fewer than 10 calls in both windows")})
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_diagnose_entity(entity_id: str, kpi: str, period: str = "month", end_date: str = "") -> str:
    """Explain a KPI for one place. Returns the actual change against the window before, the place's level against its peers
    (calls per 1,000 residential units), and why: change_explained (what raised and what lowered calls between the previous window's weeks and this
    window's weeks) and level_explained (what raises and what lowers this place's level: conditions in the period, its typical conditions, the time of
    year). Each has a raising and a lowering list; explain with the one that matches the question.
    effect_pct is the approximate percent raise (or fall) in expected calls.

    Args:
        entity_id: Place id or alias, or a site id (its change uses request-level calls; its drivers are its district's).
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
            out = {"place": _label(p), "kpi": k, "change": {"error": str(e2), "hint": "for a site use period week"}}
        peers = [] if is_site(p) else A.peers_of(p)
        if peers:
            ls = max(e - pd.Timedelta(days=27), DATA_START)
            own = store.kpi_rate_per_1k(k, p, ls, e)
            others = [store.kpi_rate_per_1k(k, q, ls, e) for q in peers]
            out["level"] = {"calls_per_1k_units": A.clean(own, 2), "period": [str(ls.date()), str(e.date())], "peer_median": A.clean(float(pd.Series(others).median()), 2),
                            "percentile_among_peers": A.percentile(own, others), "n_peers": len(peers)}
        out["change_explained"] = MV.attribute(p, k, s, e, ps, pe)
        out["level_explained"] = MV.level_view(p, k, s, e)
        return _json(out)
    except (ValueError, NotReportable) as e2:
        return _error(str(e2))


def tool_get_forecast(entity_id: str, kpi: str, view: str = "change") -> str:
    """The forecast for the week after the data, for one place and KPI: expected count, last week's count and the 4-week average,
    and the drivers behind it. view="change" compares next week with the place's last 4 weeks (what is different about next week);
    view="level" compares the place with the typical level across districts (why it is high or low). Districts are forecast directly; larger places sum their districts.

    Args:
        entity_id: Place id or alias.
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


def tool_list_drivers(kpi: str = "", driver: str = "", entity_id: str = "NYC", period: str = "month", end_date: str = "", n: int = 8) -> str:
    """What raises a KPI in a place and period. With a kpi: the conditions in the period raising it (with the calls they add) and the district's
    typical conditions that raise its level, each with its value, the citywide value and why it matters. With a driver (e.g. Moving days): the districts
    where it raises calls most (or, for a typical condition such as Restaurants, where it raises the level most). Overall drivers are in describe_metric.

    Args:
        kpi: KPI name. Required unless driver is given.
        driver: Driver name, to find the districts it pushes up most.
        entity_id: Place id or alias (default NYC), or a site id (uses its district).
        period: month (the 4 weeks, Monday to Sunday, ending on the data end or end_date, default), week, or next_week (the forecast week).
        end_date: Last day of a dated past period (YYYY-MM-DD).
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
    try:
        if driver:
            driver = internal(driver)
            if driver not in DRIVERS:
                return _error(f"unknown driver '{driver}'", drivers=list(DRIVERS))
            return _json(MV.districts_for(driver, k, ancestor(p, "District") if is_site(p) else p, period, end_date or None, int(n)))
        if not k:
            return _error("give a kpi (its positive drivers in a place) or a driver (the districts it pushes up most)")
        return _json(MV.drivers_for(p, k, period, end_date or None, int(n)))
    except ValueError as e2:
        return _error(str(e2))

def tool_list_requests(entity_id: str, kpi: str = "", start_date: str = "", end_date: str = "", n: int = T["sample_requests"]) -> str:
    """Raw 311 requests behind a KPI for a place and window: counts by descriptor, the locations with the most requests (and their repeat share), and a sample of rows.

    Args:
        entity_id: Place id or alias, or a site id from locate_address.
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
        entity_id: Place id or alias.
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
    out = {"place": _label(p), "window": [str(s.date()), str(e.date())], "events": rows}
    return _json(out)


TOOLS = [f for name, f in sorted(globals().items()) if name.startswith("tool_") and callable(f)]
