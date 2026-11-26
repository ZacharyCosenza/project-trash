"""Stage 3, model: the pooled 28-day block classifier.

train (weekly): a uniform, unweighted sample of training block-weeks per call type, built in chunks through an xgb.DataIter into a
QuantileDMatrix so the full float matrix never sits in memory; a SHAP sample across training weeks for the rules notebook and the
driver links; beeswarm plots. score (nightly): every block and call type for three periods (previous_month, month, next), with
SHAP summed by factor. validate (on demand): held-out block splits against the 13-week baseline.
"""
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
import xgboost as xgb
from sklearn.metrics import average_precision_score, roc_auc_score

from ..intermediate.features import calls_in, check_blocks, labels, materialize

SHOWN_ROLES = ("driver", "baseline", "season")


def _sigmoid(z):
    return 1 / (1 + np.exp(-z))


def _week_of(inputs, day):
    return int((pd.Timestamp(day) - pd.Timestamp(inputs["first_week"])).days // 7)


def _train_weeks(inputs, block_model):
    return _week_of(inputs, block_model["train_from"]), inputs["W"] - inputs["horizon"]


def _sample(inputs, blocks, w0, w1, rate, seed):
    """Uniform rows (block, week, kpi) over the given blocks and weeks, the same share for every call type."""
    rng = np.random.default_rng(seed)
    grid = (blocks.astype(np.int64)[:, None] * inputs["W"] + np.arange(w0, w1 + 1)[None, :]).ravel()
    parts = [(grid[rng.random(len(grid)) < rate], s) for s in inputs["kpis"]]
    keys = np.concatenate([k for k, _ in parts])
    kpi = np.concatenate([np.full(len(k), s, dtype=object) for k, s in parts])
    return keys // inputs["W"], keys % inputs["W"], kpi


class _Rows(xgb.DataIter):
    def __init__(self, inputs, feature_map, block, week, kpi, chunk):
        self.inputs, self.fmap, self.parts, self.i = inputs, feature_map, np.array_split(np.arange(len(block)), max(1, len(block) // chunk)), 0
        self.block, self.week, self.kpi = block, week, kpi
        super().__init__()

    def next(self, input_data):
        if self.i == len(self.parts):
            return False
        m = self.parts[self.i]
        X = materialize(self.inputs, self.fmap, self.block[m], self.week[m], self.kpi[m])
        input_data(data=X, label=labels(self.inputs, self.block[m], self.week[m], self.kpi[m]), feature_names=list(self.fmap.feature))
        self.i += 1
        return True

    def reset(self):
        self.i = 0


def _fit(inputs, feature_map, block, week, kpi, xgb_params, chunk):
    params = {k: v for k, v in xgb_params.items() if k not in ("num_boost_round", "max_bin")}
    dtrain = xgb.QuantileDMatrix(_Rows(inputs, feature_map, block, week, kpi, chunk), max_bin=xgb_params["max_bin"])
    return xgb.train(params, dtrain, num_boost_round=xgb_params["num_boost_round"])


def train_model(int_block_inputs, int_feature_map, block_model, xgb_params):
    """Fit the pooled classifier on a uniform sample of every block's training weeks."""
    check_blocks(int_feature_map)
    w0, w1 = _train_weeks(int_block_inputs, block_model)
    block, week, kpi = _sample(int_block_inputs, np.arange(int_block_inputs["n_blocks"]), w0, w1, block_model["sample_rate"], xgb_params["seed"])
    booster = _fit(int_block_inputs, int_feature_map, block, week, kpi, xgb_params, block_model["score_chunk_rows"])
    return {"booster": booster, "features": list(int_feature_map.feature), "trained_weeks": [w0, w1], "first_week": int_block_inputs["first_week"],
            "training_rows": int(len(block))}


def _factor_columns(feature_map):
    return feature_map.factor.values


def _contributions(model, inputs, feature_map, block, week, kpi, chunk):
    """Margin, chance and SHAP summed by factor (log-odds) for the rows, in chunks."""
    booster, factors = model["booster"], _factor_columns(feature_map)
    order = list(dict.fromkeys(factors))
    margin, phi, values = [], [], []
    for m in np.array_split(np.arange(len(block)), max(1, len(block) // chunk)):
        X = materialize(inputs, feature_map, block[m], week[m], kpi[m])
        contrib = booster.predict(xgb.DMatrix(X, feature_names=model["features"]), pred_contribs=True)
        margin.append(contrib.sum(1))
        phi.append(pd.DataFrame(contrib[:, :-1], columns=model["features"]).T.groupby(factors).sum().T[order].values.astype(np.float32))
        values.append(X)
    return np.concatenate(margin), pd.DataFrame(np.vstack(phi), columns=order), np.vstack(values)


def shap_sample(model, int_block_inputs, int_feature_map, block_model):
    """40,000 training rows per call type across training weeks, with each factor's SHAP, the margin, chance, label and every
    non-history feature value: the evidence for the business rules and the driver links."""
    inputs = int_block_inputs
    w0, w1 = model["trained_weeks"]
    rng = np.random.default_rng(1)
    n = 40000
    block = np.concatenate([rng.integers(0, inputs["n_blocks"], n) for _ in inputs["kpis"]])
    week = np.concatenate([rng.integers(w0, w1 + 1, n) for _ in inputs["kpis"]])
    kpi = np.repeat(np.array(inputs["kpis"], dtype=object), n)
    margin, phi, X = _contributions(model, inputs, int_feature_map, block, week, kpi, block_model["score_chunk_rows"])
    out = pd.DataFrame({"kpi": kpi, "block_idx": block.astype(np.int32), "week": week.astype(np.int32), "margin": margin.astype(np.float32),
                        "p": _sigmoid(margin).astype(np.float32), "y": labels(inputs, block, week, kpi)})
    out = pd.concat([out, phi.add_prefix("phi_")], axis=1)
    keep = int_feature_map[int_feature_map.role.isin(SHOWN_ROLES)].feature
    idx = [model["features"].index(f) for f in keep]
    return pd.concat([out, pd.DataFrame(X[:, idx], columns=["v_" + f for f in keep])], axis=1)


def shap_plots(model, int_block_inputs, int_feature_map):
    """One SHAP beeswarm per call type (log-odds) over 5,000 rows from the last training weeks."""
    inputs = int_block_inputs
    w0, w1 = model["trained_weeks"]
    rng = np.random.default_rng(2)
    out = {}
    for s in inputs["kpis"]:
        block, week = rng.integers(0, inputs["n_blocks"], 5000), rng.integers(max(w0, w1 - 52), w1 + 1, 5000)
        X = materialize(inputs, int_feature_map, block, week, np.full(5000, s, dtype=object))
        contrib = model["booster"].predict(xgb.DMatrix(X, feature_names=model["features"]), pred_contribs=True)
        plt.figure()
        shap.plots.beeswarm(shap.Explanation(values=contrib[:, :-1], base_values=contrib[:, -1], data=X, feature_names=model["features"]), max_display=15, show=False)
        fig = plt.gcf()
        fig.suptitle(f"{s.replace('_', ' ')}: SHAP values (log-odds)")
        fig.tight_layout()
        out[f"shap_{s}.png"] = fig
    return out


def score(model, int_block_inputs, int_feature_map, block_model):
    """Every block and call type for three periods (previous_month, month, next: the 28 days from the week after the data), with the
    chance, margin, SHAP by factor (log-odds), the rule features and, where the period has passed, whether a call came and how many."""
    inputs = int_block_inputs
    W, h = inputs["W"], inputs["horizon"]
    periods = {"previous_month": W - 2 * h, "month": W - h, "next": W}
    first = pd.Timestamp(inputs["first_week"])
    n = inputs["n_blocks"]
    frames = []
    for period, t in periods.items():
        block = np.tile(np.arange(n), len(inputs["kpis"]))
        kpi = np.repeat(np.array(inputs["kpis"], dtype=object), n)
        week = np.full(len(block), t)
        margin, phi, X = _contributions(model, inputs, int_feature_map, block, week, kpi, block_model["score_chunk_rows"])
        f = pd.DataFrame({"period": period, "period_start": str((first + pd.Timedelta(weeks=t)).date()), "period_end": str((first + pd.Timedelta(weeks=t + h, days=-1)).date()),
                          "kpi": kpi, "block_idx": block.astype(np.int32), "margin": margin.astype(np.float32), "chance": _sigmoid(margin).astype(np.float32),
                          "had_call": labels(inputs, block, week, kpi), "calls": calls_in(inputs, block, week, kpi)})
        shown = int_feature_map[int_feature_map.role.isin(SHOWN_ROLES)]
        f = pd.concat([f, phi[list(dict.fromkeys(shown.factor))].add_prefix("phi_")], axis=1)
        idx = [model["features"].index(x) for x in shown.feature]
        frames.append(pd.concat([f, pd.DataFrame(X[:, idx], columns=["v_" + x for x in shown.feature])], axis=1))
    return pd.concat(frames, ignore_index=True)


# ---------- validation (validate pipeline) ----------
def _top_k(y, score_, week, weeks, k):
    hits, rec = [], []
    for w in weeks:
        m = week == w
        o = np.argsort(-score_[m])[:k]
        hits.append(y[m][o].mean())
        rec.append(y[m][o].sum() / max(y[m].sum(), 1))
    return float(np.mean(hits)), float(np.mean(rec))


def cross_validate(int_block_inputs, int_feature_map, block_model, xgb_params, validation):
    """For each split: hold out a share of blocks, train on the rest over the training weeks before the test window, and score
    every held-out block in every test week against the baseline (the block's same-type calls in the previous weeks)."""
    inputs = int_block_inputs
    W, h = inputs["W"], inputs["horizon"]
    test_w1 = W - h
    test_w0 = test_w1 - validation["test_weeks"] + 1
    test_weeks = np.arange(test_w0, test_w1 + 1, validation["test_every"])
    w0, w1 = _week_of(inputs, block_model["train_from"]), test_w0 - h
    fmap, names = int_feature_map, list(int_feature_map.feature)
    rows = []
    for split in validation["block_splits"]:
        rng = np.random.default_rng(split)
        held_out = rng.random(inputs["n_blocks"]) < validation["holdout_share"]
        block, week, kpi = _sample(inputs, np.flatnonzero(~held_out), w0, w1, block_model["sample_rate"], split)
        booster = _fit(inputs, fmap, block, week, kpi, {**xgb_params, "seed": split}, block_model["score_chunk_rows"])
        test_blocks = np.flatnonzero(held_out)
        for s in inputs["kpis"]:
            tb, tw = np.tile(test_blocks, len(test_weeks)), np.repeat(test_weeks, len(test_blocks))
            tk = np.full(len(tb), s, dtype=object)
            X = materialize(inputs, fmap, tb, tw, tk)
            y = labels(inputs, tb, tw, tk)
            pred = booster.predict(xgb.DMatrix(X, feature_names=names))
            base = X[:, names.index("ft_own_block_13w")] + 1e-3 * X[:, names.index("ft_own_block_52w")] + 1e-6 * rng.random(len(y))
            for scorer, sc in (("model", pred), ("baseline", base)):
                p20, _ = _top_k(y, sc, tw, test_weeks, validation["top_k"][0])
                p200, r200 = _top_k(y, sc, tw, test_weeks, validation["top_k"][1])
                rows.append({"split": split, "kpi": s, "scorer": scorer, "base_rate": float(y.mean()), "average_precision": float(average_precision_score(y, sc)),
                             "auc": float(roc_auc_score(y, sc)), "precision_top_20": p20, "precision_top_200": p200, "recall_top_200": r200,
                             "expected_blocks_per_week": float(sc.sum() / len(test_weeks)) if scorer == "model" else np.nan,
                             "blocks_with_a_call_per_week": float(y.sum() / len(test_weeks))})
    return pd.DataFrame(rows)


def summarise_validation(model_validation_scores, validation):
    s = model_validation_scores
    mean = s.groupby(["kpi", "scorer"]).mean(numeric_only=True)
    out = {}
    for k in s.kpi.unique():
        m, b = mean.loc[(k, "model")], mean.loc[(k, "baseline")]
        out[k] = {"base_rate": round(m.base_rate, 4), "average_precision": round(m.average_precision, 4), "baseline_average_precision": round(b.average_precision, 4),
                  "auc": round(m.auc, 3), "baseline_auc": round(b.auc, 3), "precision_top_20": round(m.precision_top_20, 3),
                  "baseline_precision_top_20": round(b.precision_top_20, 3), "precision_top_200": round(m.precision_top_200, 3),
                  "baseline_precision_top_200": round(b.precision_top_200, 3), "expected_blocks_per_week": round(m.expected_blocks_per_week, 1),
                  "blocks_with_a_call_per_week": round(m.blocks_with_a_call_per_week, 1)}
    return {"by_kpi": out, "block_splits": validation["block_splits"], "holdout_share": validation["holdout_share"], "test_weeks": validation["test_weeks"],
            "test_every": validation["test_every"], "baseline": f"the block's calls of the same type in the previous {validation['baseline_weeks']} weeks"}


def plot_validation(model_validation_summary):
    v = model_validation_summary["by_kpi"]
    kpis = list(v)
    fig, ax = plt.subplots(figsize=(9, 4))
    x = np.arange(len(kpis))
    ax.bar(x - 0.2, [v[k]["average_precision"] for k in kpis], 0.4, label="block model")
    ax.bar(x + 0.2, [v[k]["baseline_average_precision"] for k in kpis], 0.4, label="baseline: previous 13 weeks")
    ax.set_xticks(x)
    ax.set_xticklabels([k.replace("_", " ") for k in kpis], rotation=15)
    ax.set_ylabel("average precision (higher is better)")
    ax.set_title("Held-out blocks, 28 days: block model against baseline")
    ax.legend()
    fig.tight_layout()
    return fig
