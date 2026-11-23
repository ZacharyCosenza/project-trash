from kedro.pipeline import Pipeline, node, pipeline

from .nodes import (pull_311_calls, pull_311_history, pull_baskets, pull_districts, pull_permits, pull_pluto, pull_restaurants,
                    pull_tonnage, pull_weather)

WINDOW, INGEST = "params:data_window", "params:ingest"


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 1: a full pull of every source."""
    return pipeline([
        node(pull_311_calls, [WINDOW, INGEST, "params:metrics"], "raw_311_calls", name="pull_311_calls"),
        node(pull_311_history, [INGEST, "params:metrics"], "raw_311_history", name="pull_311_history"),
        node(pull_permits, [WINDOW, INGEST], "raw_permits", name="pull_permits"),
        node(pull_tonnage, [WINDOW, INGEST], "raw_tonnage", name="pull_tonnage"),
        node(pull_weather, [WINDOW, INGEST], "raw_weather", name="pull_weather"),
        node(pull_pluto, INGEST, "raw_pluto", name="pull_pluto"),
        node(pull_restaurants, INGEST, "raw_restaurants", name="pull_restaurants"),
        node(pull_baskets, INGEST, "raw_baskets", name="pull_baskets"),
        node(pull_districts, INGEST, "raw_districts", name="pull_districts"),
    ])
