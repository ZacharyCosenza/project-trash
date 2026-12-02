"""Stage 4, final: what the chat service reads.

final_block_scores: every block and call type for three periods (previous_month, month, next), with its chance of at least one
call in the 28 days, whether one came (past periods) and, for each shown factor f, its contribution to the chance
c_f = chance - sigmoid(margin - phi_f) (the chance minus the chance without the factor) and whether the business rules surface it
(s_f). final_place_scores and final_place_explain roll blocks up to districts, boroughs and the city: expected blocks with a call
(the sum of chances) and, per factor, the sum of surfaced contributions, the expected blocks it adds or removes. Views:
level_month, level_next, change_month (month against previous_month), change_next (next against month).
"""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

SHOWN_ROLES = ("driver", "baseline", "season")
VIEWS = {"level_month": ("month", None), "level_next": ("next", None), "change_month": ("month", "previous_month"), "change_next": ("next", "month")}


def _sigmoid(z):
    return 1 / (1 + np.exp(-z))


def _shown(feature_map):
    f = feature_map[feature_map.role.isin(SHOWN_ROLES)]
    return f.groupby("factor", sort=False).agg(role=("role", "first"), first_feature=("feature", "first")).reset_index()


def _goes_up(direction, value):
    """True where a factor may push up: a fixed direction, or by its value ({up_until: x}: up at or below x; {up_from: x}: up at or above x)."""
    if isinstance(direction, dict):
        return value <= direction["up_until"] if "up_until" in direction else value >= direction["up_from"]
    return np.full(len(value), direction == "up")


def apply_driver_rules(model_block_scores, int_blocks, int_feature_map, driver_rules):
    """Contributions in probability terms and whether each is surfaced: contributing (it moves the chance by at least min_effect_pct
    percent of the chance without it) and logical (its rule). Season is always kept; factors without a rule need only contribute."""
    s = model_block_scores
    shown = _shown(int_feature_map)
    district = int_blocks.set_index("block_idx").district.reindex(s.block_idx).values
    blocks_next = s[(s.period == "next") & (s.kpi == s.kpi.iloc[0])].set_index("block_idx")
    values = [f"v_{r['value']}" for r in driver_rules["rules"].values()]
    out = s[["period", "period_start", "period_end", "kpi", "block_idx", "chance", "margin", "had_call", "calls", *values]].copy()
    floor = driver_rules["min_effect_pct"] / 100
    for r in shown.itertuples():
        c = (s.chance - _sigmoid(s.margin - s[f"phi_{r.factor}"])).values.astype(np.float32)
        out[f"c_{r.factor}"] = c
        if r.role == "season":
            out[f"s_{r.factor}"] = True
            continue
        rel = c / np.clip(s.chance.values - c, 1e-6, None)
        ok = np.abs(rel) >= floor
        rule = driver_rules["rules"].get(r.factor)
        if rule:
            v = s[f"v_{rule['value']}"].values
            if rule["when"] == "present":
                ok &= v > 0
            elif rule["when"] == "unusual":
                ok &= (v <= rule["low"]) | (v >= rule["high"])
            elif rule["when"] == "matches_level":
                median = pd.Series(blocks_next[f"v_{rule['value']}"].values, index=int_blocks.set_index("block_idx").district.reindex(blocks_next.index).values).groupby(level=0).median()
                m = pd.Series(district).map(median).values
                ok &= ((c > 0) & (v > 0) & (v >= m)) | ((c < 0) & (v <= m))
            if rule.get("direction") is not None:
                ok &= np.where(_goes_up(rule["direction"], v), c > 0, c < 0)
        out[f"s_{r.factor}"] = ok
    return out


def _ancestors(int_blocks):
    """For each block row: its district, borough and the city."""
    b = int_blocks.set_index("block_idx")
    return {"District": b.district, "Borough": b.district.str[:2], "City": pd.Series("NYC", index=b.index)}


def place_aggregates(final_block_scores, int_blocks, int_feature_map, driver_rules):
    """Districts, boroughs and the city: expected blocks with a call and, per factor and view, the expected blocks it adds or removes
    (surfaced contributions summed over their blocks) and how many blocks it pushes up or down. A change counts a factor where it is
    surfaced in either period; a factor with a direction must be surfaced now and the change must go its way; baselines are left out
    of changes."""
    s = final_block_scores
    shown = _shown(int_feature_map)
    up = _ancestors(int_blocks)
    scores, explain = [], []
    for level, parent in up.items():
        place = parent.reindex(s.block_idx).values
        g = s.assign(place_id=place).groupby(["place_id", "kpi", "period"])
        scores.append(g.agg(n_blocks=("block_idx", "size"), expected_blocks=("chance", "sum"), blocks_with_call=("had_call", "sum"),
                            calls=("calls", "sum")).reset_index().assign(level=level))
        for view, (now, before) in VIEWS.items():
            a = s[s.period == now].reset_index(drop=True)
            a_place = parent.reindex(a.block_idx).values
            rows = {"place_id": a_place, "kpi": a.kpi.values}
            frame = pd.DataFrame(rows)
            if before is not None:
                b = s[s.period == before].set_index(["kpi", "block_idx"]).reindex(pd.MultiIndex.from_arrays([a.kpi, a.block_idx])).reset_index(drop=True)
            for r in shown.itertuples():
                c_now, s_now = a[f"c_{r.factor}"].values, a[f"s_{r.factor}"].values.astype(bool)
                if before is None:
                    contrib = np.where(s_now, c_now, 0.0)
                else:
                    if r.role == "baseline":
                        continue
                    c_before, s_before = b[f"c_{r.factor}"].values, b[f"s_{r.factor}"].values.astype(bool)
                    delta = c_now - c_before
                    keep = s_now | s_before
                    rule = driver_rules["rules"].get(r.factor, {})
                    if rule.get("direction") is not None:
                        v = a[f"v_{rule['value']}"].values
                        keep = s_now & np.where(_goes_up(rule["direction"], v), delta > 0, delta < 0)
                    contrib = np.where(keep, delta, 0.0)
                frame[f"e_{r.factor}"] = contrib
                frame[f"u_{r.factor}"] = contrib > 0
                frame[f"d_{r.factor}"] = contrib < 0
            agg = frame.groupby(["place_id", "kpi"]).sum()
            for r in shown.itertuples():
                if f"e_{r.factor}" not in agg:
                    continue
                explain.append(pd.DataFrame({"place_id": agg.index.get_level_values(0), "kpi": agg.index.get_level_values(1), "level": level, "view": view,
                                             "factor": r.factor, "expected_blocks": agg[f"e_{r.factor}"].values.astype(np.float32),
                                             "blocks_up": agg[f"u_{r.factor}"].values.astype(np.int32), "blocks_down": agg[f"d_{r.factor}"].values.astype(np.int32)}))
    return pd.concat(scores, ignore_index=True), pd.concat(explain, ignore_index=True)


def _direction(x, phi):
    """'+' when higher values push the chance up, '-' when down, 'mixed' otherwise. High means above the median, or above the
    minimum when most rows sit at the minimum (as with snow or holidays)."""
    ok = ~np.isnan(x)
    x, phi = x[ok], phi[ok]
    if len(x) < 10 or np.std(x) == 0:
        return "mixed"
    high = x > x.min() if (x == x.min()).mean() > 0.5 else x > np.median(x)
    if high.all() or not high.any():
        return "mixed"
    gap, size = phi[high].mean() - phi[~high].mean(), np.abs(phi).mean() + 1e-9
    return "+" if gap > 0.5 * size else "-" if gap < -0.5 * size else "mixed"


def driver_links(model_shap_sample, int_feature_map, metrics):
    """Each factor's link to each KPI over the SHAP sample: the mean relative push on a block's chance (percent of the chance without
    the factor), rank, and direction for drivers."""
    s = model_shap_sample
    shown = _shown(int_feature_map)
    rows = []
    for kpi in metrics["kpis"]:
        k = s[s.kpi == kpi.removeprefix("tgt_")]
        for r in shown.itertuples():
            c = k.p.values - _sigmoid(k.margin.values - k[f"phi_{r.factor}"].values)
            rel = np.abs(c / np.clip(k.p.values - c, 1e-6, None))
            direction = _direction(k[f"v_{r.first_feature}"].values, k[f"phi_{r.factor}"].values) if r.role == "driver" else None
            rows.append({"factor": r.factor, "factor_type": "group" if r.factor not in metrics["drivers"] else "driver", "role": r.role, "kpi": kpi,
                         "mean_push_pct": float(rel.mean() * 100), "mean_abs_chance_points": float(np.abs(c).mean() * 100), "direction": direction})
    links = pd.DataFrame(rows)
    links["rank"] = links.groupby("kpi").mean_push_pct.rank(ascending=False, method="first").astype(int)
    return links.sort_values(["kpi", "rank"]).reset_index(drop=True)


def insights_meta(model, int_block_inputs, int_feature_map, model_validation_summary, model_block_scores, data_window, kg_tables):
    """The run's windows (data, address-level calls, block counts, training weeks, scored periods), sizes and validation."""
    end = pd.Timestamp(data_window["end"])
    first = pd.Timestamp(model["first_week"])
    w0, w1 = model["trained_weeks"]
    periods = model_block_scores.drop_duplicates("period").set_index("period")[["period_start", "period_end"]]
    return {
        "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "data_window": [data_window["start"], data_window["end"]],
        "site_calls_window": [str((end - pd.Timedelta(days=kg_tables["site_calls_days"] - 1)).date()), data_window["end"]],
        "block_calls_window": [str((end - pd.Timedelta(days=kg_tables["block_calls_days"] - 1)).date()), data_window["end"]],
        "trained_weeks": [str((first + pd.Timedelta(weeks=w0)).date()), str((first + pd.Timedelta(weeks=w1)).date())],
        "periods": {p: [r.period_start, r.period_end] for p, r in periods.iterrows()},
        "horizon_days": 7 * int_block_inputs["horizon"],
        "blocks": int(int_block_inputs["n_blocks"]),
        "features": len(int_feature_map),
        "training_rows": model["training_rows"],
        "validation": model_validation_summary,
    }


def publish(*tables):
    """The KG tables the chat service reads, copied into the final layer unchanged."""
    return tables
