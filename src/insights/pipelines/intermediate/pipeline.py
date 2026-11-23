from kedro.pipeline import Pipeline, node, pipeline

from . import aggregates as A
from . import features as F

WINDOW = "params:data_window"


def create_pipeline(**kwargs) -> Pipeline:
    """Stage 2: aggregates (places, calls, sites and observations at district level), then features (map, spine, one block per driver or group, assembled)."""
    aggregates = [
        node(A.calendar_days, ["params:calendar", WINDOW, "params:kg_tables"], "int_calendar_days", name="calendar_days"),
        node(A.districts, ["raw_districts", "params:places"], "int_districts", name="districts"),
        node(A.place_table, ["int_districts", "raw_pluto", "raw_restaurants", "raw_baskets", "params:places"], "int_places", name="place_table"),
        node(A.call_table, ["raw_311_calls", "int_places", "params:metrics", "params:places", WINDOW], "int_calls", name="call_table"),
        node(A.site_table, "int_calls", "int_sites", name="site_table"),
        node(A.recent_calls, ["int_calls", WINDOW, "params:kg_tables"], "int_calls_recent", name="recent_calls"),
        node(A.daily_observations, ["int_calls", "raw_permits", "raw_weather", "int_calendar_days", "int_districts", WINDOW],
             "int_observations_daily", name="daily_observations"),
        node(A.descriptor_daily, "int_calls", "int_descriptors_daily", name="descriptor_daily"),
        node(A.monthly_observations, ["raw_tonnage", "int_places", "params:places", WINDOW], "int_observations_monthly", name="monthly_observations"),
        node(A.context_events, ["int_calendar_days", "raw_weather", WINDOW, "params:kg_tables"], "int_context_events", name="context_events"),
    ]
    blocks = [node(func, inputs, f"int_ft_{factor}", name=f"ft_{factor}") for factor, (func, inputs) in F.FEATURE_BLOCKS.items()]
    features = [
        node(F.feature_map, ["params:metrics", "params:model_features"], "int_feature_map", name="feature_map"),
        node(F.feature_spine, ["raw_311_calls", "raw_311_history", "int_places", "int_observations_daily", "params:metrics", "params:features", "params:places"],
             "int_spine", name="feature_spine"),
        *blocks,
        node(F.assemble_features, ["int_spine", "int_feature_map", *[f"int_ft_{f}" for f in F.FEATURE_BLOCKS]], "int_features", name="assemble_features"),
    ]
    return pipeline(aggregates + features)
