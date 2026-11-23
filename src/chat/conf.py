"""The chat service reads the same conf/ as the kedro refresh: parameters and the data catalog.

CONF_ENV picks the environment (local by default, fly on Fly.io): the final layer is data/04_final/ locally, the Tigris bucket on Fly.
"""
import os
from functools import lru_cache
from pathlib import Path

from kedro.config import OmegaConfigLoader
from kedro.io import DataCatalog

from insights.settings import CONFIG_LOADER_ARGS

ROOT = Path(__file__).resolve().parents[2]
CONF_ENV = os.environ.get("CONF_ENV", "local")


@lru_cache
def _loader():
    return OmegaConfigLoader(str(ROOT / "conf"), env=CONF_ENV, **CONFIG_LOADER_ARGS)


def _anchored(path):
    return path if "://" in path or Path(path).is_absolute() else str(ROOT / path)


def _catalog(loader):
    """The kedro DataCatalog; local relative paths are anchored at the project root, URLs (s3://) are left alone."""
    config = {}
    for name, spec in loader["catalog"].items():
        spec = dict(spec)
        for key in ("filepath", "path"):
            if key in spec:
                spec[key] = _anchored(spec[key])
        config[name] = spec
    return DataCatalog.from_config(config)


@lru_cache
def params():
    return _loader()["parameters"]


@lru_cache
def catalog():
    return _catalog(_loader())


def logs_root():
    """Where web chat logs go: logs/ locally, the bucket's logs/ on Fly."""
    return _anchored(_loader()["globals"]["paths"]["logs"])
