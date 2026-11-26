"""The one mapping between internal ids and the names the agent sees.

Internal ids: KPIs are tgt_<name>, model features ft_<name>, drivers, components and factor groups are snake_case ids
(conf/base/parameters_insights.yml). Every KPI, driver, component and group has a readable `name` there, and that is all the
agent ever sees: the tools pass inputs through internal() (which accepts a name, an id, or a KPI without its prefix) and every
output through display(). Adding a metric with a name to the config needs no change here.
"""
import re

from .graph import FEATURE_MAP, KPIS, METRIC, PARAMS

GROUPS_CONFIG = PARAMS["model_features"]["groups"]
def _plain(name):
    """Names read as ordinary words in a sentence: lowercase first letter, except acronyms (DSNY holidays, ASP suspension days)."""
    return name if name[:2].isupper() else name[0].lower() + name[1:]


NAME = {m: _plain(spec["name"]) for m, spec in METRIC.items()}
NAME.update({g: _plain(spec["name"]) for g, spec in GROUPS_CONFIG.items()})
NAME.update({f"repeat_calls_{k}": f"Repeat calls ({NAME[k]})" for k in KPIS})
NAME.update({f: f.removeprefix("ft_").replace("_", " ") for f in FEATURE_MAP.feature if f.removeprefix("ft_") not in METRIC})
ROLE_NAME = {"driver": "driver", "baseline": "typical condition of the block", "prior_trend": "typical volume", "season": "time of year", "call_type": "call type"}
shown = [n for i, n in NAME.items() if i in METRIC or i in GROUPS_CONFIG]
assert len(set(shown)) == len(shown), "two KPIs, drivers, components or groups share a name in parameters_insights.yml"

TO_INTERNAL = {}
for i, name in NAME.items():
    if i in METRIC or i in GROUPS_CONFIG:
        for alias in (i, name, i.removeprefix("tgt_"), i.removeprefix("tgt_").replace("_", " ")):
            TO_INTERNAL[alias.lower()] = i
_IN_TEXT = sorted((i for i in NAME if "_" in i), key=len, reverse=True)
_PATTERN = re.compile(r"\b(" + "|".join(map(re.escape, _IN_TEXT)) + r")\b")


def internal(name):
    """A KPI, driver or group as its internal id, given its name, its id, or a KPI without the tgt_ prefix; anything else unchanged."""
    return TO_INTERNAL.get(name.strip().lower(), name) if isinstance(name, str) else name


def _text(s):
    if s in NAME:
        return NAME[s]
    if s in ROLE_NAME:
        return ROLE_NAME[s]
    return _PATTERN.sub(lambda m: NAME[m.group(1)], s)


def display(obj):
    """Replace internal ids with names in keys, values and text, all the way down. Single-word ids (restaurants, lots, season)
    are replaced only when they are the whole value, so ordinary words in text stay as they are."""
    if isinstance(obj, str):
        return _text(obj)
    if isinstance(obj, dict):
        return {display(k): display(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [display(v) for v in obj]
    return obj
