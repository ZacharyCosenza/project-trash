"""Stage 2a, intermediate blocks: tax blocks (PLUTO bbl // 10000), the level between districts and addresses that the model scores.

A block's district is the most common community district among its lots; blocks whose lots sit mostly outside the 59 districts
(parks, airports) are left out. Its centre is the mean position of its lots and its 150 m grid cell comes from a fixed origin, so
cell ids are stable between runs. Restaurants join by bbl; litter baskets go to the block of the nearest lot within
nearest_lot_max_m. Every lot address is kept as an address directory.
"""
import io
import json
import re

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

BORO = {1: "MN", 2: "BX", 3: "BK", 4: "QN", 5: "SI"}
ORIGIN = (40.45, -74.3)
CELLS_PER_ROW = 1000
LANDUSE = {1: "residential_1_2_family", 2: "residential_walkup", 3: "residential_elevator", 4: "mixed_use", 5: "commercial_office", 6: "industrial",
           7: "transport_utility", 8: "public_facilities", 9: "open_space", 10: "parking", 11: "vacant"}
PLUTO_NUM = ["unitsres", "unitstotal", "numbldgs", "lotarea", "bldgarea", "comarea", "resarea", "retailarea", "officearea", "numfloors", "yearbuilt",
             "landuse", "lottype", "latitude", "longitude"]
HOUSE_NUMBER = re.compile(r"^\S*\d\S*\s+")


def metres(lat, lon):
    """Planar metres from a fixed point in NYC (good enough for 150 m cells and 60 m nearest-lot matches)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    return np.column_stack([(lon - ORIGIN[1]) * np.cos(np.radians(40.7)) * 111320, (lat - ORIGIN[0]) * 110540])


def cell_of(lat, lon, cell_m):
    xy = metres(lat, lon)
    ok = ~np.isnan(xy).any(axis=1)
    cell = np.floor(np.nan_to_num(xy[:, 0]) / cell_m).astype(np.int64) * CELLS_PER_ROW + np.floor(np.nan_to_num(xy[:, 1]) / cell_m).astype(np.int64)
    return np.where(ok, cell, -1)


def neighbour_offsets():
    return [dx * CELLS_PER_ROW + dy for dx in (-1, 0, 1) for dy in (-1, 0, 1)]


def lots(raw_pluto):
    """PLUTO lots with numeric columns, one row per bbl."""
    p = raw_pluto.copy()
    p["bbl"] = pd.to_numeric(p.bbl, errors="coerce")
    p = p.dropna(subset=["bbl"]).drop_duplicates("bbl").reset_index(drop=True)
    p["bbl"] = p.bbl.astype("int64")
    for c in PLUTO_NUM:
        p[c] = pd.to_numeric(p[c], errors="coerce")
    p["cd"] = pd.to_numeric(p.cd, errors="coerce").fillna(0).astype(int)
    p["block_code"] = p.bbl // 10000
    return p


def _block_id(code):
    return f"{BORO[int(code) // 100000]}-{int(code) % 100000:05d}"


def _street(address):
    return HOUSE_NUMBER.sub("", str(address).upper().strip()).strip()


def _name_case(street):
    return " ".join(w if any(ch.isdigit() for ch in w) else w.capitalize() for w in street.split())


def block_table(raw_pluto, raw_restaurants, raw_baskets, places, blocks):
    """One row per tax block in the 59 districts: ids, district, centre, cell, name and searchable streets, the components of the
    static drivers (summed up to districts) and the PLUTO traits the model uses."""
    from .aggregates import _district_id
    p = lots(raw_pluto)
    valid_cd = {int(cd) for cd in places["neighbourhoods"]}
    cd = p.groupby("block_code").cd.agg(lambda s: s.value_counts().index[0])
    cd = cd[cd.isin(valid_cd)]
    p = p[p.block_code.isin(cd.index)]
    g = p.groupby("block_code")
    b = pd.DataFrame(index=cd.index)
    b["block_id"] = [_block_id(c) for c in b.index]
    b["district"] = [_district_id(c, places) for c in cd.values]
    b["lat"], b["lon"] = g.latitude.mean(), g.longitude.mean()
    b["cell"] = cell_of(b.lat.values, b.lon.values, blocks["cell_m"])
    streets = p.assign(street=p.address.map(_street)).query("street != ''").groupby("block_code").street.agg(lambda s: list(s.value_counts().index[:5]))
    streets = streets.reindex(b.index).apply(lambda v: v if isinstance(v, list) else [])
    b["name"] = [" & ".join(_name_case(s) for s in v[:blocks["name_streets"]]) or bid for v, bid in zip(streets, b.block_id)]
    b["streets"] = ["|".join(s.lower() for s in v) for v in streets]

    b["residential_units"] = g.unitsres.sum()
    b["small_bldg_units"] = p.unitsres.where(p.unitsres.between(1, 9), 0).groupby(p.block_code).sum()
    b["lots"] = g.size()
    b["vacant_industrial_lots"] = p.landuse.isin([6, 11]).groupby(p.block_code).sum()
    rest = raw_restaurants.drop_duplicates("camis").assign(bbl=lambda d: pd.to_numeric(d.bbl, errors="coerce")).dropna(subset=["bbl"])
    b["restaurant_count"] = (rest.bbl // 10000).astype("int64").value_counts().reindex(b.index).fillna(0)
    xy = p.dropna(subset=["latitude", "longitude"])
    tree = cKDTree(metres(xy.latitude, xy.longitude))
    bk = raw_baskets.assign(lat=pd.to_numeric(raw_baskets.latitude, errors="coerce"), lon=pd.to_numeric(raw_baskets.longitude, errors="coerce")).dropna(subset=["lat", "lon"])
    dist, idx = tree.query(metres(bk.lat, bk.lon))
    b["litter_basket_count"] = pd.Series(xy.block_code.values[idx[dist <= blocks["nearest_lot_max_m"]]]).value_counts().reindex(b.index).fillna(0)
    b["area_km2"] = g.lotarea.sum() * 0.09290304 / 1e6

    for c in ["unitstotal", "numbldgs", "lotarea", "bldgarea", "comarea", "resarea", "retailarea", "officearea"]:
        b[f"t_{c}"] = g[c].sum()
    b["t_max_floors"] = g.numfloors.max()
    b["t_median_year_built"] = p[p.yearbuilt > 0].groupby("block_code").yearbuilt.median()
    for code_, name in LANDUSE.items():
        b[f"t_share_{name}"] = p.landuse.eq(code_).groupby(p.block_code).mean()
    b["t_share_corner_lots"] = p.lottype.eq(3).groupby(p.block_code).mean()
    b["t_borough"] = (b.index // 100000).astype(float)
    b = b.reset_index().rename(columns={"block_code": "block_code"}).sort_values("block_code").reset_index(drop=True)
    b.insert(0, "block_idx", np.arange(len(b), dtype=np.int32))
    return b


def address_table(raw_pluto, kg_blocks):
    """Every PLUTO lot address with its block, so any address can be located, even one with no calls."""
    p = lots(raw_pluto)
    p = p[p.block_code.isin(kg_blocks.block_code)]
    a = pd.DataFrame({"address": p.address.fillna("").str.upper().str.strip(), "bbl": p.bbl.values})
    a["block_id"] = (p.block_code.map(kg_blocks.set_index("block_code").block_id)).values
    return a[a.address != ""].reset_index(drop=True)


def _deltas(ring, origin, scale):
    flat, px, py = [], 0, 0
    for lon, lat in ring:
        x, y = round((lon - origin[0]) * scale), round((lat - origin[1]) * scale)
        flat += [x - px, y - py]
        px, py = x, y
    return flat


def block_shapes(raw_block_shapes, kg_blocks, blocks):
    """Each block's outline for the page's map, from the Department of Finance tax map: a block's parts merged into one shape,
    simplified, and stored compactly as {origin, scale, ids, shapes}, where each shape is a list of polygons, each a list of rings,
    each ring a flat list of integer coordinate deltas (scale per degree from origin). Blocks with no outline are left out."""
    spec = blocks["shapes"]
    g = gpd.read_file(io.BytesIO(raw_block_shapes.encode()))
    g["block_code"] = g.boro.astype(int) * 100000 + g.block.astype(int)
    g = g[g.block_code.isin(kg_blocks.block_code)].dissolve("block_code")
    g["geometry"] = g.geometry.simplify(spec["simplify_deg"], preserve_topology=True)
    block_id = kg_blocks.set_index("block_code").block_id
    ids, shapes = [], []
    for code, geom in g.geometry.items():
        if geom is None or geom.is_empty:
            continue
        polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        shapes.append([[_deltas(r.coords, spec["origin"], spec["scale"]) for r in [p.exterior, *p.interiors]] for p in polys])
        ids.append(block_id[code])
    return json.dumps({"origin": spec["origin"], "scale": spec["scale"], "ids": ids, "shapes": shapes}, separators=(",", ":"))


def nearest_block(lat, lon, raw_pluto, kg_blocks, max_m):
    """The block of the nearest lot within max_m metres of each point (None beyond it), for calls without a bbl."""
    p = lots(raw_pluto).dropna(subset=["latitude", "longitude"])
    p = p[p.block_code.isin(kg_blocks.block_code)]
    tree = cKDTree(metres(p.latitude, p.longitude))
    xy = metres(lat, lon)
    ok = ~np.isnan(xy).any(axis=1)
    out = np.full(len(xy), None, dtype=object)
    if ok.any():
        dist, idx = tree.query(xy[ok])
        codes = p.block_code.values[idx]
        ids = kg_blocks.set_index("block_code").block_id.reindex(codes).values
        out[np.flatnonzero(ok)] = np.where(dist <= max_m, ids, None)
    return out
