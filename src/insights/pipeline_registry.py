from kedro.pipeline import Pipeline

from insights.pipelines import final, intermediate, model, raw


def register_pipelines() -> dict[str, Pipeline]:
    """The nightly run, top to bottom (kedro run): raw, intermediate, score, final. The block model is refit weekly (kedro run
    --pipelines train) and validated on demand (--pipelines validate); scripts/nightly.sh runs train on Mondays or when no model exists.
    1. raw           full pull of every source
    2. intermediate  aggregates (KG tables, blocks, addresses), the feature map and the block model's inputs
    3. train         fit the block model, its SHAP sample and beeswarms           (weekly)
       score         every block and call type for the previous month, month and next 28 days
       validate      held-out block splits against the baseline                   (on demand)
    4. final         business rules, place roll-ups, driver links, meta and the KG tables the chat reads
    """
    stages = {"raw": raw.create_pipeline(), "intermediate": intermediate.create_pipeline(), "score": model.create_score_pipeline(), "final": final.create_pipeline()}
    return {**stages, "train": model.create_train_pipeline(), "validate": model.create_validate_pipeline(), "__default__": sum(stages.values(), Pipeline([]))}
