from kedro.pipeline import Pipeline, node, pipeline

from .nodes import apply_driver_rules, driver_links, insights_meta, insights_table, publish

KG_TABLES = ["places", "sites", "calls_recent", "observations_daily", "observations_monthly", "descriptors_daily", "context_events", "feature_map"]


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 4: the insights table (with the business rules deciding which driver contributions are surfaced), driver links and meta, and the KG tables the chat reads."""
    return pipeline([
        node(insights_table, ["model_scores", "int_feature_map"], "insights_all_contributions", name="insights_table"),
        node(apply_driver_rules, ["insights_all_contributions", "int_feature_map", "params:driver_rules"], "final_insights", name="apply_driver_rules"),
        node(driver_links, ["model_scores", "int_feature_map", "params:metrics"], "final_driver_links", name="driver_links"),
        node(insights_meta, ["model", "int_features", "int_feature_map", "params:metrics", "model_validation_summary", "params:data_window", "params:kg_tables"], "final_meta", name="insights_meta"),
        node(publish, [f"int_{t}" for t in KG_TABLES], [f"final_{t}" for t in KG_TABLES], name="publish_kg_tables"),
    ])
