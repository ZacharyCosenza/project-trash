# Trash Knowledge Graph

Two services over NYC 311 trash complaints:
- **The nightly refresh** (`src/insights`, kedro):
  - pulls every source;
  - builds the knowledge-graph tables and the model features;
  - fits a weekly district forecast model and scores it with SHAP;
  - publishes one insights table plus the tables the chat needs.
- **The chat service** (`src/chat`): a Claude agent that answers questions by calling tools over the knowledge graph. It only looks values up in the published tables.

There are six KPIs, one per kind of trash call: Dirty Condition, Illegal Dumping, Missed Collection, Residential Disposal, Litter Basket and Commercial Waste. They are kept apart because each one is driven by different conditions. The graph has four parts, and every node connects to at least one KPI:
- **Places:** where each call happened, from a street location up to the city.
- **Drivers:** the conditions the weekly model uses: weather, the collection calendar, district traits and recent activity.
- **Model links:** each driver's push on each KPI, from the model's SHAP values: how large, and in which direction.
- **Bridge:** where and how often each KPI and driver is measured, and how it rolls up.

The agent compares each KPI's rolling week or month with the one before and finds where KPIs rose or fell. It also forecasts next week for each district, and attributes past changes and the forecast to drivers using SHAP values. It is an analytics tool: results are numbers against a baseline, and nothing is classed as a problem, on track or off track.

Data covers 2025-01-01 to 2026-11-15; the model also reads 2024 counts as lag history. The research behind the candidate drivers is in [docs/NOTES.md](docs/NOTES.md).

## 1. System

```mermaid
flowchart TB
  subgraph nightly["Nightly refresh: kedro run (src/insights)"]
    direction TB
    RAW["1. raw<br/>full pull of every source<br/>data/01_raw (S3)"]
    INT["2. intermediate<br/>aggregates: KG tables<br/>features: spine, one block per driver, assembled<br/>data/02_intermediate"]
    MOD["3. model<br/>fit, validate, SHAP plots, score every district-week<br/>data/03_model"]
    FIN["4. final<br/>insights table (week and month, all KPIs and features, SHAP labels)<br/>driver links, meta, KG tables<br/>data/04_final (server)"]
    RAW --> INT --> MOD --> FIN
  end
  SRC["NYC Open Data, Open-Meteo"] --> RAW
  FIN --> CHAT["Chat service (src/chat)<br/>graph, tools, skills, Claude agent"]
  CHAT --> ANS["Answer: numbers only,<br/>model attribution, not cause"]
```

## 2. The nightly refresh

| Stage | Pipeline | What it does | Writes |
|---|---|---|---|
| 1 | `raw` | Pulls every source in full: 311 trash requests, 2024 daily counts, DOB permits, DSNY tonnage, Central Park weather, PLUTO lots, restaurants, litter baskets, community district boundaries | `raw_*` in `data/01_raw` |
| 2 | `intermediate` | **Aggregates:** the KG tables (places with district components, calls with their site and repeat flag, the site directory, recent request-level calls, daily observations and descriptor counts by district, monthly tonnage, context events, the daily calendar of holidays and ASP days). **Features:** the feature map, the district × week spine with targets, one block per driver or group, assembled and checked | `int_*` in `data/02_intermediate` |
| 3 | `model` | Fits the model, validates it three ways against two naive baselines, draws a SHAP beeswarm per KPI, and scores every district-week (predictions and SHAP per feature) | `model_*` in `data/03_model` |
| 4 | `final` | The insights table, driver links and meta, plus copies of the KG tables the chat reads | `final_*` in `data/04_final` |

```
.venv/bin/kedro run                                                  # the nightly run, all four stages
.venv/bin/kedro run --params "data_window.end=$(date -d yesterday +%F)"   # nightly, with yesterday as the last day of data
.venv/bin/kedro run --pipelines intermediate,model,final             # rebuild without pulling (about 70 s)
.venv/bin/kedro run --nodes ft_snowfall_cm                           # refresh one feature block
```

**Storage.** [conf/base/globals.yml](conf/base/globals.yml) sets one path per layer, and every dataset in [conf/base/catalog.yml](conf/base/catalog.yml) is written under one of them. Raw data is meant to live in S3, off the server: set `paths.raw` to an `s3://` path in `conf/local/globals.yml`, put the credentials in `conf/local/credentials.yml`, and install `s3fs`. Intermediate and model can move the same way, because the chat reads only the final layer.

**Configuration** (`conf/base/`, read by both services):

| File | Holds |
|---|---|
| `globals.yml` | Where each data layer lives |
| `catalog.yml` | Every dataset, in flow order: raw, intermediate, model, final |
| `parameters_insights.yml` | Everything the nightly refresh uses, in flow order: data window and sources, places, calendar rules, metrics (KPIs, drivers, components, each with a readable `name`), model features and each factor's role, feature and model settings, and the driver business rules (`driver_rules`) |
| `parameters_chat.yml` | The chat service: agent and grader models, answer format, logging, tool defaults, peer levels |

**Calendar rules.** DSNY holidays and ASP days work for any year:
- Fixed days are written as month and day (07-04).
- Floating days are the nth weekday of a month (4th Thursday of November).
- Easter-based days are offsets from Easter.
- Lunar and other religious days (Eid, Passover, Lunar New Year, Diwali) are listed by date and need adding for each new year.

## 3. Places and sites

Places form a tree: City → Borough → District (the 59 community districts). Every place has one parent, and values roll up along the tree. Below the districts are sites: the address (or rounded location, if a request has no address) of 311 trash requests.

```mermaid
flowchart BT
  SITE["Site<br/>address of 311 trash requests<br/>request-level calls: last 28 days"] --> DIST["District<br/>community district"]
  DIST --> BORO["Borough"]
  BORO --> CITY["City"]
```

| Level | How many | Holds | Source |
|---|---|---|---|
| Site | 157,528 addresses in the directory; about 9,600 with requests in the last 28 days | its recent requests: KPI, descriptor, day, repeat flag | 311 `incident_address`, lat/lon |
| District | 59 | KPI and repeat counts by day, descriptor counts, refuse tonnage, static-driver components (residential units, lots, restaurants, baskets, area), model forecasts and SHAP | 311 `community_board`, PLUTO, DOHMH, DSNY, DOB, the model |
| Borough | 5 | nothing of its own; districts roll up into it | |
| City | 1 | weather, DSNY holidays, ASP days, moving days | Open-Meteo, calendar rules |

**How things are placed:**
- A request belongs to the district of its community board, the same rule the model uses for its targets. About 0.8% of requests have no regular board and are left out.
- Tax lots, restaurants, baskets and permits are placed in districts by point-in-polygon.
- Sites are a table, not graph nodes. The site directory lists every address with a trash request since the data starts, so any of them can be located. Request-level calls are published for the recent window only.

## 4. Time

Calls are recorded by date. Request-level calls for sites cover the last 28 days; district counts cover the whole window. Comparisons use two rolling windows ending on the current day (the latest data): a week (7 days) and a month (28 days). Each is compared with the window of the same length just before it; there is no year-long baseline. A dated question (the week starting February 22) moves the window's end date.

Model weeks run Monday to Sunday and exist only in the model and the insights table. There, a month is the 4 model weeks ending on a week. The data ends on a Sunday, so the rolling week and month line up with the model's.

Filing follows the work week. Five KPIs run 21–35% lower on Saturdays, and Missed Collection runs from 0.44 of its average on Monday to 1.34 on Friday. So windows cover whole multiples of 7 days.

## 5. Metrics

Internally, KPIs are `tgt_<name>`, model features `ft_<name>`, and drivers and groups snake_case ids. Each has a readable `name` in `parameters_insights.yml` (Dirty condition, Snowfall, DSNY holidays, Typical volume of sanitation issues), and the chat shows only those names, and accepts them as inputs, at the tool boundary ([src/chat/names.py](src/chat/names.py)), so the agent only ever sees `dirty_condition`. The mapping comes from the prefixes, so adding a KPI or feature needs no change there.

### KPIs

All six are counts of 311 requests, measured on District (by community board) and by day, and rolled up by sum; a site has its own counts for the recent window. Calls per 1,000 residential units (over the same window) can be reported for districts, boroughs and the city. Ranking by that rate is how the tool answers "most" or "least" questions about places.

| KPI | Definition | Complaint types | What the calls are (2025 descriptor shares) | 2025 | 2026 to Nov 15 |
|---|---|---|---|---|---|
| dirty_condition (DC) | Count of 311 Dirty Condition requests created in the period, reporting trash, litter or other debris on a street or sidewalk. | Dirty Condition | trash on street or sidewalk 90%; dog waste, dirt, glass, syringes | 61,047 | 64,479 |
| illegal_dumping (ID) | Count of 311 Illegal Dumping requests created in the period, asking DSNY to remove material dumped on public space. | Illegal Dumping | removal request 89%, chronic dumping 11% | 39,002 | 35,008 |
| missed_collection (MC) | Count of 311 Missed Collection requests created in the period, reporting trash, recycling, compost or bulky items not picked up on the scheduled day. | Missed Collection | trash 29%, compost 27%, recycling 27%, bulky 17% | 42,977 | 31,166 |
| residential_disposal (RD) | Count of 311 Residential Disposal Complaint requests created in the period, reporting a residential building breaking set-out rules. | Residential Disposal Complaint | not secure 33%, not separated 18%, set out too early or late 14%, left at another residence 11%, bin not used 11% | 16,392 | 12,422 |
| litter_basket (LB) | Count of 311 Litter Basket Complaint and Litter Basket Request requests created in the period, about overflowing or misused public baskets or asking for one. | Litter Basket Complaint, Litter Basket Request | overflowing or misused; new or replacement basket | 5,316 | 5,200 |
| commercial_waste (CW) | Count of 311 Dumpster Complaint and Commercial Disposal Complaint requests created in the period, about business waste or dumpsters. | Dumpster Complaint, Commercial Disposal Complaint | overflowing or blocking dumpster; business waste left out | 3,637 | 3,425 |

### Drivers

Every driver is a feature of the weekly model (§6); candidates that didn't help the model were removed. "Lever" means DSNY or the City controls the driver; "context" means it explains a change but can't be pulled. "Static" drivers don't change within the data, so they set a place's level and have no timing.

| Driver | Definition | Model features: input | Measured on | Time grain | Roll-up | Source | Lever or context |
|---|---|---|---|---|---|---|---|
| small_bldg_unit_share | Residential units in buildings with 1-9 units divided by all residential units, from PLUTO tax lots in the place. | `ft_small_bldg_unit_share`: Share of residential units in 1-9 unit buildings | District | year (static) | ratio | PLUTO | context |
| restaurants | Unique DOHMH-inspected restaurants (camis) in the place per 1,000 residential units. | `ft_restaurants_per_1k_units`: Restaurants per 1,000 residential units | District | year (static) | ratio | DOHMH restaurant inspections (43nn-pn8j) | context |
| vacant_industrial_lot_share | Tax lots that are vacant or industrial (PLUTO land use 11 or 6) divided by all tax lots. | `ft_vacant_industrial_lot_share`: Share of tax lots vacant or industrial | District | year (static) | ratio | PLUTO | context |
| litter_baskets | DSNY litter baskets located in the place per square km of land. | `ft_litter_baskets_per_km2`: DSNY litter baskets per square km | District | year (static) | ratio | DSNY Litter Basket Inventory (8znf-7b2c) | lever |
| refuse_tons | Tons of refuse DSNY collected in the district, from the monthly tonnage report, prorated to the window. | `ft_refuse_tons_per_unit`: Refuse tons per residential unit in the last published month (about six weeks earlier) | District | month | sum | DSNY Monthly Tonnage (ebb7-mvp5) | context |
| temp_max | Daily maximum temperature at Central Park in °C, averaged over the window. | `ft_temp_max_last_week`: Mean daily high at Central Park in the previous week (C) | City | day | mean | Open-Meteo archive | context |
| rain_mm | Daily rainfall at Central Park in mm, summed over the window. | `ft_rain_last_week`: Rainfall at Central Park in the previous week (mm) | City | day | sum | Open-Meteo archive | context |
| wind_max | Daily maximum wind speed at Central Park in km/h, averaged over the window. | `ft_wind_max_last_week`: Mean daily maximum wind at Central Park in the previous week (km/h) | City | day | mean | Open-Meteo archive | context |
| snowfall_cm | Daily snowfall at Central Park in cm, summed over the window. | `ft_snowfall_last_week`: Snowfall at Central Park in the previous week (cm) | City | day | sum | Open-Meteo archive | context |
| moving_days | Days in the window that fall on the last 2 or first 3 days of a month, when leases turn over. | `ft_moving_days`: Days in the target week on the last 2 or first 3 days of a month | City | day | sum | calendar rule | context |
| collection_suspended | DSNY no-collection holidays in the window (New Year, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas). | `ft_holiday_days`: DSNY no-collection holidays in the target week | City | day | max | DSNY holiday notices | lever |
| asp_suspended | Weekdays in the window with alternate side parking suspended that are not DSNY holidays, so no mechanical broom passes. | `ft_asp_days`: Weekdays with alternate side parking suspended (not DSNY holidays) in the target week | City | day | max | DOT ASP calendars 2025, 2026 | lever |
| construction_permits | DOB NOW building permits issued in the place, counted by issue date. | `ft_permits_4w`: DOB NOW permits issued in the previous 4 weeks (log) | District | day | sum | DOB NOW Approved Permits (rbx6-tga4) | context |

### Components

These exist only as the numerator or denominator of a driver ratio.

| Component | Part of | Measured on | Time grain |
|---|---|---|---|
| small_bldg_units, residential_units | small_bldg_unit_share (residential units are also the denominator for calls per 1,000 units) | District (from PLUTO lots) | year |
| restaurant_count | restaurants | District | year |
| vacant_industrial_lots, lots | vacant_industrial_lot_share | District (from PLUTO lots) | year |
| litter_basket_count, area_km2 | litter_baskets | District | year |

Values only roll up. A ratio rolls up its parts and then divides, and a metric is never reported below the level it is measured on.

## 6. Model, drivers and the insights table

**The model.** Multi-output XGBoost (one tree per output) predicts each district's weekly count of the six call types on the log scale, from 47 features. It trains on 2025-02-03 to 2026-11-09 and forecasts 2026-11-16 to 2026-11-22.

**Features** ([src/insights/pipelines/intermediate/features.py](src/insights/pipelines/intermediate/features.py)):
- `feature_spine`: every district and week, with the six targets.
- One block node per driver or group adds its `ft_` columns. The blocks are listed in `FEATURE_BLOCKS`, and each is saved as `int_ft_<factor>`.
- `assemble_features` joins them and refuses a mismatch with `feature_map`:
  - a configured factor with no block;
  - a block for an unmapped factor;
  - a column that belongs to another factor.
- **To add a driver:** write its block function, add it to `FEATURE_BLOCKS`, and map its features in `parameters_insights.yml` (model_features).

**Factor roles.** Every factor has one role, and the chat words it as a cause, never mentioning a model:
- **driver:** changes over time and raises or lowers calls in a period (weather, DSNY holidays, ASP days, moving days, refuse tonnage, permits).
- **baseline**, shown as typical conditions of the district (size and residential density, building mix, restaurants, vacant or industrial land, baskets): why a district's level is higher or lower than elsewhere. Never described as a change or as adding calls, and left out of changes between periods.
- **prior_trend**, the typical volume of sanitation issues: every call type's past weekly counts, the same weeks a year earlier, and the share of recent calls at repeat locations. The model uses it, but the chat never shows it: prior and rolling versions of a KPI don't explain anything.
- **season**, shown as the time of year.

Static drivers are baselines by rule (`time_grain: static` in `parameters_insights.yml` (metrics)); groups name their role in `parameters_insights.yml` (model_features). The factors that aren't drivers:

| Factor | Role | Features |
|---|---|---|
| prior_trends | prior_trend | `ft_{kpi}_repeat_share_4w`, `ft_{kpi}_last_week`, `ft_{kpi}_mean_4w`, `ft_{kpi}_mean_13w`, `ft_{kpi}_year_ago_3w` |
| season | season | `ft_month`, `ft_week_of_year` |
| district_size | baseline | `ft_log_residential_units`, `ft_units_per_km2` |

**Validation** (normalised MAE, lower is better; plot in `data/03_model/plot_validation.png`):

| Scheme | Model | Naive: 4-week mean | Naive: last week |
|---|---|---|---|
| Future weeks | 0.498 | 0.5201 | 0.6176 |
| Held-out districts | 0.4646 | 0.507 | 0.5955 |
| Random rows | 0.4498 | 0.5066 | 0.5952 |

**The insights table** (`final_insights`, 3,078,030 rows) has one row per district, grain (week or month), period, KPI and feature, with these columns:
- `district`, `grain`, `period_start`, `period_end`, `is_forecast`
- `kpi`, `actual`, `predicted`
- `feature`, `factor`, `factor_type`, `value`, `shap`

`factor` and `factor_type` are the SHAP label: the KG driver or group the feature belongs to. For a month, `actual` and `predicted` are 4-week sums, `value` is the 4-week mean, and `shap` is the 4-week mean weighted by predicted count. The forecast week has no actual count.

**Driver links** (`final_driver_links`) give each driver's or group's link to each KPI:
- **Push:** the mean absolute SHAP value, summed over the factor's features, shown as a percent push on the prediction.
- **Direction:** "+" if weeks with higher driver values get higher predictions, "-" if lower, otherwise mixed.

**Mean push on the prediction (%), by factor and call type** (sign shows the direction for drivers and baselines):

| Factor | Role | DC | ID | MC | RD | LB | CW |
|---|---|---|---|---|---|---|---|
| prior_trends | prior_trend | 41.0 | 46.7 | 64.1 | 44.3 | 36.0 | 22.8 |
| season | season | 5.4 | 5.7 | 9.2 | 7.7 | 3.9 | 2.1 |
| snowfall_cm | driver | 2.3 - | 2.4 - | 20.0 - | 0.4 - | 1.3 - | 0.5 |
| temp_max | driver | 2.9 - | 1.8 + | 5.1 | 2.1 - | 2.0 + | 2.7 + |
| rain_mm | driver | 2.6 | 2.3 | 4.2 - | 3.6 + | 1.0 | 1.3 + |
| small_bldg_unit_share | baseline | 0.3 - | 2.4 + | 5.2 + | 2.7 + | 1.2 - | 1.1 + |
| asp_suspended | driver | 1.0 + | 0.1 + | 6.7 - | 1.7 + | 0.7 + | 0.3 + |
| construction_permits | driver | 0.7 + | 0.6 | 1.0 + | 1.4 + | 2.2 + | 4.6 + |
| district_size | baseline | 1.4 | 1.3 | 2.4 | 2.1 | 1.2 | 2.0 |
| wind_max | driver | 1.6 - | 0.8 | 4.2 + | 1.2 | 1.0 | 0.8 - |
| collection_suspended | driver | 0.2 + | 0.0 + | 7.9 - | 0.1 - | 0.4 - | 0.1 - |
| refuse_tons | driver | 0.9 + | 0.9 + | 0.9 | 1.1 | 2.2 - | 1.4 - |
| moving_days | driver | 0.8 + | 2.1 + | 1.7 | 1.6 + | 0.4 + | 0.4 + |
| litter_baskets | baseline | 0.5 + | 0.6 - | 1.8 - | 1.0 + | 1.9 + | 0.7 |
| restaurants | baseline | 0.5 - | 0.5 | 0.4 - | 0.7 + | 0.8 | 2.2 + |
| vacant_industrial_lot_share | baseline | 0.4 | 0.9 + | 0.5 | 0.9 - | 0.7 - | 1.0 - |

Prior counts dominate every call type's forecast. Among the factors the chat shows, the clearest are:
- **Snow, DSNY holidays and ASP days:** for missed collection.
- **Rain:** for residential disposal.
- **Construction permits:** for commercial waste.

**Business rules: which driver contributions are surfaced.** Every contribution stays in the insights table, but the `final` stage marks it `surfaced` (with a `surface_reason`) only if it is:
1. **Contributing:** its push is at least `min_effect_pct` (1%, about the median absolute push of all driver contributions).
2. **Logical to raise,** for drivers with a rule:

| Driver | Rule | Why |
|---|---|---|
| Moving days, DSNY holidays, ASP suspension days, Snowfall | present in the period, and pushing its logical way: moving days and ASP days only up, DSNY holidays only down, light snow (up to 3 cm) up and heavy snow down | Absence pushes too (no snow: missed collection +6.8%), and absence isn't a reason. Against-direction pushes don't make sense: ASP days lowering missed collection (-8%) runs against actual calls (+16 points) |
| Rainfall, Temperature, Wind | unusual: at or below the 20th or at or above the 80th percentile of weekly values | Effects concentrate in dry or wet, cold or hot, calm or windy weeks |
| Construction permits | unusual: bottom or top fifth of 4-week permits (about 108 or 315) | Commercial waste rises steadily with permits |
| Small-building share, restaurants, vacant or industrial land, litter baskets | matches the district's level: a push up only if the district has at least the median district's amount, a push down only if at most | Up to 70% of their pushes pointed against the district's own value (vacant land), which would say a district is high because of something it has little of |
| Refuse tonnage, district size and density | contributing only | No clear pattern across their range |

The rules, thresholds and their evidence are in `parameters_insights.yml` (driver_rules), and the analysis behind them is `notebooks/driver_rules.ipynb`. The time of year is always kept. The chat counts a driver only where it is surfaced. For a borough or the city, it uses only the districts where the driver passed. For a change between periods, the driver must pass in either period; a driver with a direction must be present in the current period and the change must go its way (so the rebound after a holiday is not credited to the holiday).

**How the chat answers.** Short and plain: what is happening, with its measure and comparison, then why. For example:

> Throgs Neck, Co-op City is the worst area for illegal dumping in the Bronx, 1.64 calls per 1,000 residential units over the four weeks ending November 15 against a Bronx median of 0.68. This is mostly due to its high share of units in small buildings (0.47 against 0.40 in the typical district), where residents set bags out at the curb themselves, and its vacant or industrial land, which attracts illegal dumping.

- **Direction:** every explanation comes as two lists, `raising` and `lowering`. The answer uses only the one that matches the question.
- **Kinds of factor:**
  - A condition in the period comes with its push.
  - A typical condition of the district comes with its value against the typical (median) district and no size.
  - Each factor has a short reason (`explains` in `parameters_insights.yml`).
- **Left out:** prior and rolling versions of the KPI, earlier windows unless the question asks about a change, rival places for a "worst" question, quotation marks, and any mention of a model.
- **Style editor:** a pass rewrites every answer to these rules, and a check sends back any answer containing quotes, "model", "predicted" or "typical volume".
- `get_forecast` gives next week's expected count with the drivers behind it:
  - **Change:** against the place's last 4 weeks.
  - **Level:** against the typical level.
- `diagnose_entity` explains a change (`change_explained`) or a place's level against its peers (`level_explained`).
- `list_drivers` gives what raises a KPI in a place and period. Given a driver instead, it ranks the districts where it raised calls most.
- `describe_metric` gives the drivers overall, each with whether more of it means more or fewer calls.

**Drivers tested and removed.** Eight candidates didn't improve the forecast on future weeks or held-out districts: reporting propensity, disorder, commercial lot share, pickups per week, permitted events, neighbouring districts' dumping, DSNY summonses and holiday season ([docs/NOTES.md](docs/NOTES.md)).

## 7. The chat service

It loads the final layer through the same catalog as kedro ([src/chat/conf.py](src/chat/conf.py)), builds the place graph and model links, and refuses to start if:
- a place has two parents;
- a driver has no model feature or no weighted link to any KPI;
- a feature is mapped twice;
- the links disagree with the feature map.

```
.venv/bin/python -m chat.run --chat                                    # multi-turn chat in the terminal (add --trace to see tool calls)
.venv/bin/python -m chat.run --ask "Why is dumping high in BK 5?"      # one ungraded question
.venv/bin/python -m chat.run                                           # run eval/experiments.yaml through the agent and grader
.venv/bin/python -m chat.run --only 4 7                                # selected questions
```

The chat page ([src/chat/web/](src/chat/web/)) streams answers in the browser behind a PIN, logs each turn to `logs/chat/<date>/` and has a Reset button. Run it with `.venv/bin/python -m chat.web` (http://127.0.0.1:8080, or set `PORT`).

The agent runs `claude-sonnet-5-5` and the grader `claude-opus-5-5`. The key is read from `ANTHROPIC_KEY` or the keys file named in `parameters_chat.yml`.

### Tools

| Tool | What it does |
|---|---|
| load_skill(name) | Loads a workflow; always the first call |
| describe_schema() | Levels, the six KPIs, the drivers and feature groups, comparison periods, the model's weeks and validation |
| find_metrics(text) | Maps a phrase ("dumping", "missed pickup", "snow") to a KPI or a driver |
| describe_metric(metric) | For a KPI: complaint types, descriptors and model links. For a driver: grain, roll-up and the KPIs it moves |
| find_entities(name, type, scope) | Finds a district or borough by name, neighbourhood or code ("Bushwick", "BK 4", "304", "BKN04") |
| get_entity(entity_id) | Where a place or site sits, and its static driver values; for a site, its recent requests by KPI |
| locate_address(address) | Finds an address in the site directory: its site id, district and requests in the recent window |
| get_metric_series(entity, metric, start, end, grain) | A KPI or driver over time, optionally split by descriptor; a site's KPIs cover the recent window |
| compare_kpi(entity, kpi, period, end_date) | One KPI (or all six combined) for one place or site: rolling week or month against the one before, and calls per 1,000 residential units (not for sites) |
| rank_entities_by_change(kpi, level, scope, period, by) | One row per district or borough, ranked by change, by calls per 1,000 residential units, or by count; level Site ranks addresses inside a scope within the recent window; kpi "all" combines the six |
| diagnose_entity(entity, kpi, period, end_date) | The actual change, the level against peers, and the drivers behind both; for a site, its own change and its district's model |
| get_forecast(entity, kpi, view) | Next week's expected count with last week's and the 4-week average, and the drivers behind it |
| list_drivers(kpi or driver, entity, period, end_date) | What raises a KPI in a place and period (surfaced conditions and typical conditions), or the districts a driver raises up most |
| list_requests(entity, kpi, start, end, n) | Request-level calls in the recent window for a place or site: descriptors, top sites, repeat share and a sample |
| list_context_events(entity, start, end) | DSNY holidays, ASP days, snow, heavy rain and heat days, and 311 data breaks |

### Skills

| Skill | Use for | Main tools |
|---|---|---|
| summarize-changes | "What changed this week?" across the six KPIs | rank_entities_by_change, compare_kpi |
| locate | "Where is dumping up?", from boroughs to districts to addresses | rank_entities_by_change, find_entities |
| explain-drivers | "Why did it rise or fall?", "Why is it high here?", "What is pushing it up?", "Which districts do moving days affect?", "What drives a KPI?", and holidays or storms (filing rules, suspensions) | diagnose_entity, list_drivers, describe_metric, get_metric_series, list_context_events |
| forecast-next-week | "What is expected next week in BX 4, and why?" | get_forecast, list_drivers |
| drill-to-address | "What is going on at this address?" in the recent window | locate_address, get_entity, list_requests |
| entity-lookup | Where a place sits, its building mix, restaurants and baskets | get_entity, locate_address |
| trust-and-lineage | Definitions, sources, freshness and known breaks | describe_metric, describe_schema |

## 8. Layout

| Path | Holds |
|---|---|
| `src/insights/` | The kedro package: `pipeline_registry.py` (the flow), `pipelines/raw`, `pipelines/intermediate` (`aggregates.py`, `features.py`), `pipelines/model`, `pipelines/final` |
| `src/chat/` | `conf.py` (conf and catalog), `graph.py` (place tree, metrics, model links, load checks), `store.py` (values by place and window), `analysis.py` (comparisons, peers, rankings), `model_view.py` (forecasts and SHAP attribution from the insights table), `names.py` (internal and display names), `tools.py`, `agent.py`, `grader.py`, `tracing.py`, `run.py`, `skills/`, `web/` (the chat page) |
| `conf/base/` | Configuration for both services (§2) |
| `conf/fly/` | Fly overrides: every layer and the logs in the Tigris bucket |
| `Dockerfile`, `fly.toml`, `scripts/nightly.sh` | The image, the chat app and the nightly refresh (§9) |
| `data/` | `01_raw`, `02_intermediate`, `03_model`, `04_final` |
| `notebooks/` | `ml_model.ipynb` (features, validation, driver links and SHAP beeswarms) and `driver_rules.ipynb` (the analysis behind the driver business rules), read from the model and final layers |
| `eval/` | `experiments.yaml`: 17 questions with expected behaviour |
| `logs/` | One JSON log, and an optional trace, per eval or chat run |

## 9. Deploy

The chat page runs on Fly.io as `trash-chat` and the nightly refresh as a scheduled machine on `trash-refresh`. Both use one image and keep every layer in a Tigris bucket. Each refresh overwrites every layer, then restarts the chat so it loads the new data. Setup, secrets, operations and costs are in [docs/DEPLOY.md](docs/DEPLOY.md).
