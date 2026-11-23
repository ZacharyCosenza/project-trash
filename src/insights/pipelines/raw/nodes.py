"""Stage 1, raw: pull every source in full from NYC Open Data (Socrata) and Open-Meteo, each night.

Each node returns one table; the catalog decides where it is stored (data/01_raw locally, S3 in production).
"""
import json
import logging
import time
import urllib.parse
import urllib.request

import pandas as pd

log = logging.getLogger(__name__)


def _get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=590) as r:
                return r.read()
        except Exception as e:
            log.warning("retry %s (%s): %s", url[:90], i, repr(e)[:80])
            time.sleep(5 * (i + 1))
    raise RuntimeError(url)


def _soql(ingest, dataset, params):
    return json.loads(_get(ingest["socrata"].format(ingest["datasets"][dataset]) + ".json?" + urllib.parse.urlencode(params)))


def _paged(ingest, dataset, params):
    rows, offset, page = [], 0, ingest["page_size"]
    while True:
        batch = _soql(ingest, dataset, {**params, "$limit": page, "$offset": offset, "$order": params.get("$order", ":id")})
        rows += batch
        offset += page
        if len(batch) < page:
            break
    log.info("%s: %d rows", dataset, len(rows))
    return pd.DataFrame(rows)


def _trash_types(metrics):
    types = [t for spec in metrics["kpis"].values() for t in spec["complaint_types"]]
    return "(" + ",".join(f"'{t}'" for t in types) + ")"


def _months(start, end_exclusive):
    """(month key, first day, first day after) for each month overlapping [start, end_exclusive)."""
    starts = pd.date_range(pd.Timestamp(start).to_period("M").start_time, end_exclusive - pd.Timedelta(days=1), freq="MS")
    return [(f"{a:%Y-%m}", max(a, pd.Timestamp(start)), min(a + pd.offsets.MonthBegin(1), end_exclusive)) for a in starts]


def pull_311_calls(data_window, ingest, metrics):
    """Every trash request in the window, asked for one month at a time."""
    end = pd.Timestamp(data_window["end"]) + pd.Timedelta(days=1)
    months = []
    for _, a, b in _months(data_window["start"], end):
        where = f"created_date >= '{a:%Y-%m-%d}' and created_date < '{b:%Y-%m-%d}' and complaint_type in{_trash_types(metrics)}"
        months.append(_paged(ingest, "calls", {"$select": "unique_key,created_date,complaint_type,descriptor,community_board,latitude,longitude,incident_address,bbl", "$where": where}))
    return pd.concat(months, ignore_index=True)


def pull_311_history(ingest, metrics):
    """Daily trash counts by community board and complaint type before the window, read only as model lag history.
    Aggregates time out over long spans, so one month per request."""
    rows = []
    for _, a, b in _months(ingest["history"]["start"], pd.Timestamp(ingest["history"]["end"])):
        rows += _soql(ingest, "calls", {"$select": "community_board,complaint_type,date_trunc_ymd(created_date) as day,count(*) as n",
                                        "$where": f"created_date >= '{a:%Y-%m-%d}' and created_date < '{b:%Y-%m-%d}' and complaint_type in{_trash_types(metrics)}",
                                        "$group": "community_board,complaint_type,day", "$limit": 50000})
    return pd.DataFrame(rows)


def pull_permits(data_window, ingest):
    end = pd.Timestamp(data_window["end"]) + pd.Timedelta(days=1)
    return _paged(ingest, "permits", {"$select": "job_filing_number,work_type,filing_reason,issued_date,latitude,longitude,community_board",
                                      "$where": f"issued_date >= '{data_window['start']}' and issued_date < '{end:%Y-%m-%d}'"})


def pull_tonnage(data_window, ingest):
    return _paged(ingest, "tonnage", {"$where": f"month >= '{pd.Timestamp(data_window['start']).year}'"})


def pull_weather(data_window, ingest):
    w = ingest["weather"]
    q = {"latitude": w["latitude"], "longitude": w["longitude"], "start_date": data_window["start"], "end_date": data_window["end"], "daily": w["daily"], "timezone": w["timezone"]}
    return json.loads(_get(w["url"] + "?" + urllib.parse.urlencode(q)))


def pull_pluto(ingest):
    return _paged(ingest, "pluto", {"$select": "bbl,cd,unitsres,landuse,latitude,longitude"})


def pull_restaurants(ingest):
    return _paged(ingest, "restaurants", {"$select": "camis,latitude,longitude,community_board", "$group": "camis,latitude,longitude,community_board", "$order": "camis"})


def pull_baskets(ingest):
    return _paged(ingest, "baskets", {"$select": "baskettype,latitude,longitude"})


def pull_districts(ingest):
    return _get(ingest["socrata"].format(ingest["datasets"]["districts"]) + ".geojson?$limit=500").decode()
