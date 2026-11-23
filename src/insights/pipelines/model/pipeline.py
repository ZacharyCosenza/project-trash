from kedro.pipeline import Pipeline, node, pipeline

from .nodes import cross_validate, plot_validation, score, shap_plots, summarise_validation, train_model

DATA = {"features": "int_features", "metrics": "params:metrics", "feature_map": "int_feature_map"}


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 3: the model, its validation, its SHAP plots, and its scores (predictions and SHAP for every district-week)."""
    return pipeline([
        node(train_model, {**DATA, "xgb_params": "params:xgb"}, "model", name="train_model"),
        node(cross_validate, {**DATA, "xgb_params": "params:xgb", "validation": "params:validation"}, "model_validation_scores", name="cross_validate"),
        node(summarise_validation, {"scores": "model_validation_scores", "metrics": "params:metrics", "validation": "params:validation"},
             "model_validation_summary", name="summarise_validation"),
        node(plot_validation, "model_validation_summary", "model_plot_validation", name="plot_validation"),
        node(shap_plots, {"model": "model", **DATA}, "model_shap_plots", name="shap_plots"),
        node(score, {"model": "model", **DATA}, "model_scores", name="score"),
    ])
