from kedro.pipeline import Pipeline, node, pipeline

from . import nodes as M

INPUTS = ["int_block_inputs", "int_feature_map"]


def create_train_pipeline(**kwargs) -> Pipeline:
    """Weekly: fit the block model, draw its SHAP sample and beeswarms."""
    return pipeline([
        node(M.train_model, [*INPUTS, "params:block_model", "params:xgb"], "model", name="train_model"),
        node(M.shap_sample, ["model", *INPUTS, "params:block_model"], "model_shap_sample", name="shap_sample"),
        node(M.shap_plots, ["model", *INPUTS], "model_shap_plots", name="shap_plots"),
    ])


def create_score_pipeline(**kwargs) -> Pipeline:
    """Nightly: score every block and call type for the previous month, the month and the next 28 days."""
    return pipeline([node(M.score, ["model", *INPUTS, "params:block_model"], "model_block_scores", name="score")])


def create_validate_pipeline(**kwargs) -> Pipeline:
    """On demand: held-out block splits against the 13-week baseline."""
    return pipeline([
        node(M.cross_validate, [*INPUTS, "params:block_model", "params:xgb", "params:validation"], "model_validation_scores", name="cross_validate"),
        node(M.summarise_validation, ["model_validation_scores", "params:validation"], "model_validation_summary", name="summarise_validation"),
        node(M.plot_validation, "model_validation_summary", "model_plot_validation", name="plot_validation"),
    ])
