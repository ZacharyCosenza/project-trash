from kedro.pipeline import Pipeline

from insights.pipelines import final, intermediate, model, raw


def register_pipelines() -> dict[str, Pipeline]:
    """The nightly run, top to bottom (kedro run):
    1. raw           full pull of every source
    2. intermediate  aggregates (KG tables), then model features
    3. model         fit, validate, SHAP plots, score every district-week
    4. final         the week/month insights table with SHAP labels, driver links, and the KG tables the chat reads
    """
    stages = {"raw": raw.create_pipeline(), "intermediate": intermediate.create_pipeline(), "model": model.create_pipeline(), "final": final.create_pipeline()}
    return {**stages, "__default__": sum(stages.values(), Pipeline([]))}
