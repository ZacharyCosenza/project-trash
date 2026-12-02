from kedro.pipeline import Pipeline, node, pipeline

from . import aggregates as A
from . import blocks as B
from . import features as F

WINDOW = "params:data_window"


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 2: aggregates (places, blocks, addresses, calls, sites, block counts and district observations), then the feature map and
    the compact inputs the block model builds its rows from."""
    aggregates = [
        node(A.calendar_days, ["params:calendar", WINDOW, "params:kg_tables"], "int_calendar_days", name="calendar_days"),
        node(A.districts, ["raw_districts", "params:places"], "int_districts", name="districts"),
        node(A.district_shapes, ["int_districts", "params:kg_tables"], "int_district_shapes", name="district_shapes"),
        node(B.block_table, ["raw_pluto", "raw_restaurants", "raw_baskets", "params:places", "params:blocks"], "int_blocks", name="block_table"),
        node(B.address_table, ["raw_pluto", "int_blocks"], "int_addresses", name="address_table"),
        node(B.block_shapes, ["raw_block_shapes", "int_blocks", "params:blocks"], "int_block_shapes", name="block_shapes"),
        node(A.place_table, ["int_districts", "int_blocks", "params:places"], "int_places", name="place_table"),
        node(A.call_table, ["raw_311_calls", "int_places", "int_blocks", "raw_pluto", "params:metrics", "params:places", WINDOW, "params:blocks"],
             "int_calls", name="call_table"),
        node(A.site_table, ["int_calls", WINDOW, "params:kg_tables"], "int_sites", name="site_table"),
        node(A.recent_calls, ["int_calls", WINDOW, "params:kg_tables"], "int_calls_recent", name="recent_calls"),
        node(A.block_calls_daily, ["int_calls", "int_blocks", WINDOW, "params:kg_tables"], "int_block_calls_daily", name="block_calls_daily"),
        node(A.daily_observations, ["int_calls", "raw_permits", "raw_weather", "int_calendar_days", "int_blocks", WINDOW],
             "int_observations_daily", name="daily_observations"),
        node(A.descriptor_daily, "int_calls", "int_descriptors_daily", name="descriptor_daily"),
        node(A.monthly_observations, ["raw_tonnage", "int_places", "params:places", WINDOW], "int_observations_monthly", name="monthly_observations"),
        node(A.context_events, ["int_calendar_days", "raw_weather", WINDOW, "params:kg_tables"], "int_context_events", name="context_events"),
    ]
    features = [
        node(F.feature_map, ["params:metrics", "params:model_features"], "int_feature_map", name="feature_map"),
        node(F.block_inputs, ["int_blocks", "int_calls", "raw_permits", "raw_weather", "int_calendar_days", "int_observations_monthly", "params:metrics",
                              "params:block_model", WINDOW, "params:blocks"], "int_block_inputs", name="block_inputs"),
    ]
    return pipeline(aggregates + features)
