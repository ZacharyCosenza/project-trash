"""Kedro settings. The config loader reads conf/base, then the run environment (local by default, fly on Fly.io), merging
nested keys softly so an environment can override one value (for example xgb.n_jobs). ${env:NAME} reads an environment
variable (the Tigris bucket name). The chat service builds its loader from the same arguments (src/chat/conf.py)."""
import os


def _env(name, default=None):
    return os.environ.get(name, default)


CONFIG_LOADER_ARGS = {
    "base_env": "base",
    "default_run_env": "local",
    "custom_resolvers": {"env": _env},
    "merge_strategy": {"parameters": "soft", "globals": "soft"},
}
