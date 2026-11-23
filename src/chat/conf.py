"""The chat service reads the same conf/ as the kedro refresh: parameters and the data catalog."""
from functools import lru_cache
from pathlib import Path

from kedro.config import OmegaConfigLoader
from kedro.io import DataCatalog

ROOT = Path(__file__).resolve().parents[2]


@lru_cache
def _loader():
    return OmegaConfigLoader(str(ROOT / "conf"), base_env="base", default_run_env="local")


@lru_cache
def params():
    return _loader()["parameters"]


@lru_cache
def catalog():
    """The kedro DataCatalog; local relative paths are anchored at the project root, URLs (s3://) are left alone."""
    config = {}
    for name, spec in _loader()["catalog"].items():
        spec = dict(spec)
        for key in ("filepath", "path"):
            if key in spec and "://" not in spec[key] and not Path(spec[key]).is_absolute():
                spec[key] = str(ROOT / spec[key])
        config[name] = spec
    return DataCatalog.from_config(config)
