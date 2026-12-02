from kedro.pipeline import Pipeline, node, pipeline

from .nodes import apply_driver_rules, driver_links, insights_meta, place_aggregates, publish

KG_TABLES = ["places", "blocks", "addresses", "sites", "calls_recent", "block_calls_daily", "observations_daily", "observations_monthly", "descriptors_daily",
             "context_events", "feature_map", "district_shapes", "block_shapes"]


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 4: block contributions with the business rules, place roll-ups, driver links and meta, and the KG tables the chat reads."""
    return pipeline([
        node(apply_driver_rules, ["model_block_scores", "int_blocks", "int_feature_map", "params:driver_rules"], "final_block_scores", name="apply_driver_rules"),
        node(place_aggregates, ["final_block_scores", "int_blocks", "int_feature_map", "params:driver_rules"], ["final_place_scores", "final_place_explain"],
             name="place_aggregates"),
        node(driver_links, ["model_shap_sample", "int_feature_map", "params:metrics"], "final_driver_links", name="driver_links"),
        node(insights_meta, ["model", "int_block_inputs", "int_feature_map", "model_validation_summary", "model_block_scores", "params:data_window", "params:kg_tables"],
             "final_meta", name="insights_meta"),
        node(publish, [f"int_{t}" for t in KG_TABLES], [f"final_{t}" for t in KG_TABLES], name="publish_kg_tables"),
    ])
