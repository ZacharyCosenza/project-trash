# Trash Knowledge Graph

A knowledge graph of NYC 311 trash complaints, plus a Claude chat agent that answers questions over it.

**Live:** [trash-chat.fly.dev](https://trash-chat.fly.dev) (PIN required) · **Code:** [ZacharyCosenza/project-trash](https://github.com/ZacharyCosenza/project-trash)

- **The nightly refresh** (`src/insights`, kedro):
  - pulls every source;
  - builds the knowledge-graph tables and the model features;
  - fits a weekly forecast model per district and explains it with SHAP;
  - publishes an insights table that the chat only looks values up in.
- **The chat** (`src/chat`): a Claude agent that answers questions with tools over the published tables. It runs in the terminal, or as a PIN-locked web page on Fly.io.

It is an analytics tool. Results are numbers against a comparison, and nothing is labelled a problem, on track or off track.

| Section | Covers |
|---|---|
| [1. Data](#1-data) | Sources, coverage and time conventions |
| [2. Knowledge graph](#2-knowledge-graph) | Places, KPIs, drivers, components, and how the tables are built |
| [3. Model, features and business rules](#3-model-features-and-business-rules) | Features, factor roles, validation, SHAP, driver rules, the insights table |
| [4. Chat](#4-chat) | Answer style, tools, skills, the web page and the eval |
| [5. Engineering and deployment](#5-engineering-and-deployment) | Architecture, pipeline stages, configuration, layout and Fly.io |

## 1. Data

```mermaid
flowchart LR
  subgraph open["NYC Open Data"]
    C311["311 service requests<br/>erm2-nwe9"]
    PLUTO["PLUTO tax lots<br/>64uk-42ks"]
    REST["Restaurant inspections<br/>43nn-pn8j"]
    BASK["Litter baskets<br/>8znf-7b2c"]
    TON["DSNY monthly tonnage<br/>ebb7-mvp5"]
    PERM["DOB NOW permits<br/>rbx6-tga4"]
    CD["Community districts<br/>5crt-au7u"]
  end
  WX["Open-Meteo archive<br/>Central Park, daily"]
  CAL["Calendar rules<br/>(conf)"]

  C311 --> KPI["KPIs, sites,<br/>request-level calls"]
  CD --> PLACE["Places<br/>(point-in-polygon)"]
  PLUTO & REST & BASK --> STATIC["District traits<br/>(static drivers)"]
  TON & PERM --> DDRV["District drivers<br/>(monthly, daily)"]
  WX & CAL --> CDRV["City drivers<br/>(weather, holidays, ASP, moving days)"]
```

Every source is pulled in full on each refresh (the `raw` stage) from NYC Open Data's Socrata API and the Open-Meteo archive.

| Source | Dataset | What is used | Feeds |
|---|---|---|---|
| 311 service requests | `erm2-nwe9` | Trash complaint types from 2025-01-01 to the last complete day (two days back; the newest published day is partial); 2024 daily counts as lag history only | KPIs, sites, request-level calls, prior trends |
| PLUTO | `64uk-42ks` | Tax lots: residential units, building size, land use | Residential units, small-building share, vacant or industrial land |
| DOHMH restaurant inspections | `43nn-pn8j` | Unique restaurants | Restaurants per 1,000 units |
| DSNY litter basket inventory | `8znf-7b2c` | Basket locations | Baskets per km² |
| DSNY monthly tonnage | `ebb7-mvp5` | Refuse tons by district | Refuse tons per unit |
| DOB NOW approved permits | `rbx6-tga4` | Permits by issue date | Construction permits |
| Community district boundaries | `5crt-au7u` | Polygons and land area | Placing lots, restaurants, baskets and permits in districts |
| Open-Meteo archive | Central Park | Daily high, rain, snow, wind | Weather drivers |
| Calendar rules | `parameters_insights.yml` (calendar) | DSNY holidays, ASP suspensions, moving days | Event drivers |

**Calendar rules work for any year:**

| Kind | Written as | Example |
|---|---|---|
| Fixed | Month and day | 07-04 |
| Floating | Nth weekday of a month | 4th Thursday of November |
| Easter-based | Offset from Easter | Good Friday |
| Lunar and other religious days | A dated list, extended each year | Eid, Passover, Lunar New Year, Diwali |

**Time conventions:**

| Concept | Rule |
|---|---|
| Recording | Calls are recorded by date |
| Comparison windows | A rolling week (7 days) or month (28 days) ending on the latest day, against the window of the same length just before it. There is no year-long baseline. A dated question moves the end date |
| Whole weeks | Filing follows the work week (five KPIs run 21–35% lower on Saturdays; missed collection runs from 0.44 of average on Monday to 1.34 on Friday), so windows are whole multiples of 7 days |
| Model weeks | Monday to Sunday. A model month is the 4 weeks ending on a week. The data ends on a Sunday, so rolling windows line up with model weeks |
| Request-level calls | Last 28 days only; district counts cover the whole window |

The research behind the candidate drivers is in [docs/NOTES.md](docs/NOTES.md).

## 2. Knowledge graph

```mermaid
flowchart LR
  subgraph places["Places"]
    direction BT
    SITE["Site<br/>address of a 311 request"] --> DIST["District<br/>59 community districts"] --> BORO["Borough<br/>5"] --> CITY["City"]
  end
  KPI["KPI<br/>6 call types"]
  DRV["Driver<br/>13"]
  COMP["Component<br/>ratio parts"]
  KPI -- "counted on (by day)" --> DIST
  KPI -.->|request-level, last 28 days| SITE
  DRV -- "district traits, tonnage, permits" --> DIST
  DRV -- "weather and calendar" --> CITY
  COMP -- "numerator or denominator" --> DRV
  DRV == "model link: push and direction" ==> KPI
```

Every node connects to at least one KPI. The graph has four kinds of object:

| Object | What it is | Where it lives |
|---|---|---|
| Places | The tree City → Borough → District, with sites (addresses) below districts | `final_places`, `final_sites` |
| Metrics | KPIs, drivers and their components, each measured on one level and grain | `parameters_insights.yml` (metrics) |
| Model links | Each driver's push on each KPI, with its direction (§3) | `final_driver_links` |
| Bridge | Where and how often each metric is measured, and how it rolls up | The metric definitions below |

### Places

| Level | How many | Holds | Source |
|---|---|---|---|
| Site | 157,528 addresses in the directory; about 9,600 with requests in the last 28 days | Its recent requests: KPI, descriptor, day, repeat flag | 311 `incident_address`, lat/lon |
| District | 59 | KPI and repeat counts by day, descriptor counts, refuse tonnage, static-driver components, forecasts and SHAP | 311 `community_board`, PLUTO, DOHMH, DSNY, DOB, the model |
| Borough | 5 | Nothing of its own; districts roll up into it | |
| City | 1 | Weather, DSNY holidays, ASP days, moving days | Open-Meteo, calendar rules |

| Placement rule | Detail |
|---|---|
| Requests | Belong to the district of their community board, the same rule as the model's targets. About 0.8% have no regular board and are left out |
| Lots, restaurants, baskets, permits | Placed in districts by point-in-polygon |
| Sites | A table, not graph nodes. The directory lists every address with a trash request since the data starts, so any can be located; request-level calls are published for the last 28 days only |
| Roll-up | Values only roll up. A ratio rolls up its parts, then divides. A metric is never reported below the level it is measured on |

### KPIs

All six are counts of 311 requests, measured by district and day and rolled up by sum; a site has its own counts for the recent window. "Worst" and "best" questions rank places by calls per 1,000 residential units over the same window.

| KPI | Complaint types | What the calls are (2025 descriptor shares) | 2025 | 2026 to Nov 15 |
|---|---|---|---|---|
| Dirty condition | Dirty Condition | Trash on street or sidewalk 90%; dog waste, dirt, glass, syringes | 61,047 | 64,479 |
| Illegal dumping | Illegal Dumping | Removal request 89%, chronic dumping 11% | 39,002 | 35,008 |
| Missed collection | Missed Collection | Trash 29%, compost 27%, recycling 27%, bulky 17% | 42,977 | 31,166 |
| Residential disposal | Residential Disposal Complaint | Not secure 33%, not separated 18%, set out too early or late 14%, left at another residence 11%, bin not used 11% | 16,392 | 12,422 |
| Litter basket | Litter Basket Complaint, Litter Basket Request | Overflowing or misused; new or replacement basket | 5,316 | 5,200 |
| Commercial waste | Dumpster Complaint, Commercial Disposal Complaint | Overflowing or blocking dumpster; business waste left out | 3,637 | 3,425 |

### Drivers

Every driver is a feature of the weekly model; candidates that didn't help the model were removed (§3). "Lever" means DSNY or the City controls it; "context" means it explains a change but can't be pulled. Static drivers don't change within the data, so they set a district's level.

| Driver | Definition | Level | Grain | Roll-up | Source | Lever or context |
|---|---|---|---|---|---|---|
| Small-building share | Residential units in 1–9 unit buildings ÷ all residential units | District | Static | Ratio | PLUTO | Context |
| Restaurants | Restaurants per 1,000 residential units | District | Static | Ratio | DOHMH | Context |
| Vacant or industrial land | Vacant or industrial tax lots ÷ all lots | District | Static | Ratio | PLUTO | Context |
| Litter baskets | Baskets per km² of land | District | Static | Ratio | DSNY | Lever |
| Refuse tonnage | Refuse tons per residential unit, last published month (about six weeks back) | District | Month | Sum | DSNY | Context |
| Temperature | Mean daily high at Central Park, previous week (°C) | City | Day | Mean | Open-Meteo | Context |
| Rainfall | Rainfall at Central Park, previous week (mm) | City | Day | Sum | Open-Meteo | Context |
| Wind | Mean daily maximum wind, previous week (km/h) | City | Day | Mean | Open-Meteo | Context |
| Snowfall | Snowfall at Central Park, previous week (cm) | City | Day | Sum | Open-Meteo | Context |
| Moving days | Days on the last 2 or first 3 days of a month | City | Day | Sum | Calendar rule | Context |
| DSNY holidays | No-collection holidays (New Year, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas) | City | Day | Max | DSNY notices | Lever |
| ASP suspension days | Weekdays with alternate side parking suspended that aren't DSNY holidays | City | Day | Max | DOT ASP calendars | Lever |
| Construction permits | DOB NOW permits issued, previous 4 weeks | District | Day | Sum | DOB | Context |

### Components

These exist only as parts of a driver ratio.

| Component | Part of |
|---|---|
| Small-building units, residential units | Small-building share; residential units are also the denominator for calls per 1,000 units |
| Restaurant count | Restaurants |
| Vacant or industrial lots, all lots | Vacant or industrial land |
| Basket count, land area | Litter baskets |

### Naming

| Kind | Internal id | Shown as |
|---|---|---|
| KPI | `tgt_<name>` | Readable name, e.g. Dirty condition |
| Model feature | `ft_<name>` | The factor it belongs to, e.g. Snowfall |
| Driver or group | snake_case id | Readable name, e.g. DSNY holidays, Time of year |

Each id has a `name` in `parameters_insights.yml`. The chat shows only names and accepts names or ids at the tool boundary ([src/chat/names.py](src/chat/names.py)), so the agent never sees an internal id. The mapping comes from the prefixes, so adding a KPI or feature needs no code change there.

### How the tables are built

```mermaid
flowchart LR
  RAW["raw<br/>full pull of every source"] --> AGG["intermediate: aggregates<br/>places, calls, sites, recent calls,<br/>daily observations, descriptors,<br/>monthly tonnage, context events, calendar"]
  RAW --> FEAT["intermediate: features<br/>district x week spine,<br/>one block per driver, assembled"]
  FEAT --> MODEL["model<br/>fit, validate, SHAP, score"]
  AGG --> FINAL["final<br/>KG tables, insights table,<br/>driver links, meta"]
  MODEL --> FINAL
  FINAL --> CHAT["chat<br/>reads final only"]
```

| Stage | Pipeline | Builds | Writes |
|---|---|---|---|
| 1 | `raw` | A full pull of every source in §1 | `raw_*` in `data/01_raw` |
| 2 | `intermediate` | **Aggregates:** the KG tables (places, calls with site and repeat flag, site directory, recent request-level calls, daily observations and descriptors by district, monthly tonnage, context events, daily calendar). **Features:** the feature map, the district × week spine with targets, one block per driver, assembled and checked | `int_*` in `data/02_intermediate` |
| 3 | `model` | Fit, three-way validation, SHAP beeswarms, a score for every district-week | `model_*` in `data/03_model` |
| 4 | `final` | The insights table, driver links and meta, plus the KG tables the chat reads | `final_*` in `data/04_final` |

## 3. Model, features and business rules

### The model

| Item | Value |
|---|---|
| Algorithm | Multi-output XGBoost (one tree per output) |
| Target | Each district's weekly count of each of the six call types, on the log scale |
| Features | 47 |
| Training | Every complete week since 2025-02-03 |
| Forecast | The week after the data ends |
| Explanation | SHAP values for every district, week, KPI and feature |

### Features

Built in [src/insights/pipelines/intermediate/features.py](src/insights/pipelines/intermediate/features.py):

| Step | What it does |
|---|---|
| `feature_spine` | Every district and week, with the six targets |
| One block per driver or group | Adds that factor's `ft_` columns; listed in `FEATURE_BLOCKS`, each saved as `int_ft_<factor>` |
| `assemble_features` | Joins the blocks and refuses a mismatch with `feature_map`: a factor with no block, a block for an unmapped factor, or a column belonging to another factor |

**To add a driver:** write its block function, add it to `FEATURE_BLOCKS`, and map its features in `parameters_insights.yml` (model_features).

### Factor roles

Every factor has one role, which sets how the chat words it. The chat states factors as causes and never mentions a model.

| Role | Factors | Features | How the chat words it |
|---|---|---|---|
| Driver | Weather, DSNY holidays, ASP days, moving days, refuse tonnage, permits | One or two per driver | A condition in the period that raised or lowered calls, with its push |
| Baseline | Small-building share, restaurants, vacant or industrial land, baskets, district size | `ft_log_residential_units`, `ft_units_per_km2` and the static drivers | **Typical conditions of the district**: why its level is higher or lower ("due to"), with its value against the median district. Never a change, never "adds" |
| Prior trend | Prior trends | `ft_{kpi}_last_week`, `_mean_4w`, `_mean_13w`, `_year_ago_3w`, `_repeat_share_4w` | Never shown: a KPI's own history doesn't explain it |
| Season | Time of year | `ft_month`, `ft_week_of_year` | The time of year |

### Validation

Three schemes, each against two naive baselines. The score is normalised MAE, where lower is better.

| Scheme | Model | Naive: 4-week mean | Naive: last week |
|---|---|---|---|
| Future weeks | **0.499** | 0.520 | 0.618 |
| Held-out districts | **0.464** | 0.507 | 0.596 |
| Random rows | **0.450** | 0.507 | 0.595 |

![Model against naive baselines by validation scheme](docs/images/validation.png)

The model beats both baselines in every scheme.

### Driver links

`final_driver_links` gives each factor's link to each KPI:

| Field | Meaning |
|---|---|
| Push | Mean absolute SHAP value, summed over the factor's features, as a percent push on the prediction |
| Direction | `+` if weeks with higher values get higher predictions, `-` if lower, otherwise mixed |

![Mean push on the prediction by factor and call type](docs/images/drivers_by_call_type.png)

Prior trends dominate every call type. Among the factors the chat shows, the clearest links are:

| Factor | Strongest on |
|---|---|
| Snowfall, DSNY holidays, ASP days | Missed collection |
| Rainfall | Residential disposal |
| Construction permits | Commercial waste |
| Small-building share | Missed collection, residential disposal, illegal dumping |

### SHAP by call type

Each feature's SHAP values across every district-week. Colour shows the feature's value; position shows the push on the prediction (log scale).

| | |
|---|---|
| ![Dirty condition](docs/images/shap_dirty_condition.png) | ![Illegal dumping](docs/images/shap_illegal_dumping.png) |
| ![Missed collection](docs/images/shap_missed_collection.png) | ![Residential disposal](docs/images/shap_residential_disposal.png) |
| ![Litter basket](docs/images/shap_litter_basket.png) | ![Commercial waste](docs/images/shap_commercial_waste.png) |

### Business rules: which contributions are surfaced

Every contribution stays in the insights table. The `final` stage marks it `surfaced`, with a `surface_reason`, only if it is:
1. **Contributing:** its push is at least `min_effect_pct`, 1%, about the median absolute push of all driver contributions.
2. **Logical,** for drivers with a rule:

| Driver | Rule | Why |
|---|---|---|
| Moving days, DSNY holidays, ASP days, snowfall | **Present** in the period, and pushing its **logical direction**: moving days and ASP days up, holidays down, light snow (up to 3 cm) up, heavy snow down | Absence pushes too (no snow: missed collection +6.8%), and absence isn't a reason. Against-direction pushes don't make sense |
| Rainfall, temperature, wind | **Unusual:** at or below the 20th, or at or above the 80th, percentile of weekly values | Effects concentrate in dry or wet, cold or hot, calm or windy weeks |
| Construction permits | **Unusual:** bottom or top fifth of 4-week permits (about 108 or 315) | Commercial waste rises steadily with permits |
| Small-building share, restaurants, vacant or industrial land, baskets | **Matches the district's level:** a push up only if the district has at least the median district's amount, a push down only if at most | Up to 70% of pushes pointed against the district's own value, which would say a district is high because of something it has little of |
| Refuse tonnage, district size | Contributing only | No clear pattern across their range |

| How the chat applies the rules | |
|---|---|
| A district | Counts a driver only where it is surfaced |
| A borough or the city | Uses only the districts where the driver passed |
| A change between periods | The driver must pass in either period. A driver with a direction must also be present now, and the change must go its way, so the rebound after a holiday isn't credited to the holiday |
| Time of year | Always kept |

The rules and thresholds are in `parameters_insights.yml` (driver_rules); the analysis is in [notebooks/driver_rules.ipynb](notebooks/driver_rules.ipynb).

### Drivers tested and removed

Eight candidates didn't improve the forecast on future weeks or held-out districts: reporting propensity, disorder, commercial lot share, pickups per week, permitted events, neighbouring districts' dumping, DSNY summonses and holiday season ([docs/NOTES.md](docs/NOTES.md)).

### The insights table

`final_insights` has 3,078,030 rows: one per district, grain (week or month), period, KPI and feature.

| Column | Meaning |
|---|---|
| `district`, `grain`, `period_start`, `period_end`, `is_forecast` | Where and when; the forecast week has no actual count |
| `kpi`, `actual`, `predicted` | The call type and its counts; for a month, 4-week sums |
| `feature`, `factor`, `factor_type` | The feature and its SHAP label: the driver or group and its role |
| `value`, `shap` | The feature's value and push; for a month, the 4-week mean, and for `shap` the mean weighted by predicted count |
| `surfaced`, `surface_reason` | Whether the business rules let the chat use it, and why not |

## 4. Chat

### How it answers

Short and plain, in at most three sentences: what is happening, with its measure and the comparison, then why. For example:

> Throgs Neck, Co-op City is the worst area for illegal dumping in the Bronx, 1.64 calls per 1,000 residential units over the four weeks ending November 15 against a Bronx median of 0.68. This is mostly due to its high share of units in small buildings (0.47 against 0.40 in the typical district), where residents set bags out at the curb themselves, and its vacant or industrial land, which attracts illegal dumping.

| Rule | Detail |
|---|---|
| Direction | Every explanation comes as `raising` and `lowering` lists; the answer uses only the one that matches the question |
| Conditions in the period | Come with their push and how they changed (`value_change`) |
| Typical conditions | Come with the district's value against the median district, worded "due to", with no size |
| Reasons | Each factor has a short reason (`explains` in `parameters_insights.yml`) |
| Left out | A KPI's prior or rolling history, earlier windows unless the question asks about a change, rival places for a "worst" question, quotation marks, any mention of a model |
| Style editor | A second pass rewrites every answer to these rules and streams it; a check repairs any answer with quotes, "model", "predicted" or "typical volume" |

The agent runs `claude-sonnet-5-5`; the eval grader runs `claude-opus-5-5`.

### Tools

| Tool | What it does |
|---|---|
| `load_skill(name)` | Loads a workflow; always the first call |
| `describe_schema()` | Levels, KPIs, drivers and groups, comparison periods, model weeks and validation |
| `find_metrics(text)` | Maps a phrase ("dumping", "missed pickup", "snow") to a KPI or driver |
| `describe_metric(metric)` | For a KPI: complaint types, descriptors and drivers. For a driver: grain, roll-up and the KPIs it moves, with whether more means more or fewer calls |
| `find_entities(name, type, scope)` | Finds a district or borough by name, neighbourhood or code ("Bushwick", "BK 4", "304") |
| `get_entity(entity_id)` | Where a place or site sits and its static driver values; for a site, its recent requests |
| `locate_address(address)` | Finds an address in the site directory: its district and recent requests |
| `get_metric_series(entity, metric, start, end, grain)` | A KPI or driver over time, optionally by descriptor |
| `compare_kpi(entity, kpi, period, end_date)` | Rolling week or month against the one before, and calls per 1,000 units |
| `rank_entities_by_change(kpi, level, scope, period, by)` | Districts or boroughs ranked by change, rate or count; sites ranked inside a scope for the recent window |
| `diagnose_entity(entity, kpi, period, end_date)` | Explains a change (`change_explained`) or a level against peers (`level_explained`) |
| `get_forecast(entity, kpi, view)` | Next week's expected count and the drivers behind it, against the last 4 weeks or the typical level |
| `list_drivers(kpi or driver, entity, period, end_date)` | What raises a KPI in a place and period, or the districts a driver raises most |
| `list_requests(entity, kpi, start, end, n)` | Request-level calls in the recent window: descriptors, top sites, repeat share, a sample |
| `list_context_events(entity, start, end)` | DSNY holidays, ASP days, snow, heavy rain and heat days, and 311 data breaks |

### Skills

| Skill | Use for | Main tools |
|---|---|---|
| summarize-changes | "What changed this week?" | `rank_entities_by_change`, `compare_kpi` |
| locate | "Where is dumping up?", from boroughs to addresses | `rank_entities_by_change`, `find_entities` |
| explain-drivers | Why a KPI rose, fell or is high; what pushes it; which districts a driver affects; holidays and storms | `diagnose_entity`, `list_drivers`, `describe_metric`, `list_context_events` |
| forecast-next-week | "What is expected next week in BX 4, and why?" | `get_forecast`, `list_drivers` |
| drill-to-address | "What is going on at this address?" | `locate_address`, `get_entity`, `list_requests` |
| entity-lookup | Where a place sits, its building mix, restaurants and baskets | `get_entity`, `locate_address` |
| trust-and-lineage | Definitions, sources, freshness and known breaks | `describe_metric`, `describe_schema` |

### The web page

[src/chat/web/](src/chat/web/) serves a chat page in NYC blue and orange.

| Feature | Detail |
|---|---|
| PIN | Locked behind a PIN (`CHAT_PIN`); 3 wrong PINs lock an IP out for 24 hours |
| Streaming | Shows progress lines while the agent works ("Finding the place"), then streams the answer |
| Conversations | Keeps the last 6 turns per browser; Reset starts a new conversation |
| Concurrency | Several visitors can chat at once |
| Logs | One JSON file per turn under `logs/chat/<date>/`: question, draft and final answer, tool calls, tokens, cost and time |

### Running it and the eval

```bash
.venv/bin/python -m chat.web # the web page on http://127.0.0.1:8080 (set PORT to change)
.venv/bin/python -m chat.run --chat # multi-turn chat in the terminal (--trace shows tool calls)
.venv/bin/python -m chat.run --ask "Why is dumping high in BK 5?" # one ungraded question
.venv/bin/python -m chat.run # the eval: eval/experiments.yaml through the agent and grader
.venv/bin/python -m chat.run --only 4 7 # selected questions
```

The API key comes from `ANTHROPIC_KEY`, or locally from the keys file named in `conf/local/parameters_local.yml`.

### Validation

The eval ([eval/experiments.yaml](eval/experiments.yaml)) has 18 questions, each with the expected answer written from the tool outputs. The agent (`claude-sonnet-5-5`) answers each one. A grader (`claude-opus-5-5`) then marks it pass or fail: is it correct and complete, is it grounded in the tool results, and does it follow the answer style? Skill routing is checked in code. The latest run, after the address-ranking fix:

| Skill | Example question | Questions | Passed |
|---|---|---|---|
| summarize-changes | What changed the most this week? | 1 | 1 |
| locate | What is the worst address for illegal dumping in the city? | 3 | 3 |
| explain-drivers | Why is illegal dumping so high in East New York compared with other Brooklyn districts? | 8 | 8 |
| forecast-next-week | What is expected for missed collection in Staten Island 1 next week, and why? | 2 | 2 |
| drill-to-address | What's going on at 957 Woodycrest Avenue in the Bronx? | 2 | 2 |
| trust-and-lineage | How many rat complaints were there in Harlem last month? (declines: not a trash KPI) | 2 | 2 |
| **Total** | | **18** | **18** |

| Measure | Result |
|---|---|
| Answers passed | 18 of 18 |
| Skill routed correctly | 18 of 18 |
| Tool calls per question | 2.9 on average; 1 recoverable tool error in 52 calls |
| Time per question | 5.9 s median, 8.2 s at most |
| Cost per question | $0.055 for the agent, plus $0.016 for the grader |

Each question was run once, and the grader hasn't been checked against human labels. Earlier runs of the same set passed 14 and 16 of 17. The miss in the 16-of-17 run was an incomplete answer, not a wrong number: a ranking that didn't say how many districts the driver reached.

On load, the chat checks the graph and refuses to start if:
- a place has two parents;
- a driver has no feature or no link to any KPI;
- a feature is mapped twice;
- the links disagree with the feature map.

## 5. Engineering and deployment

### Architecture

```mermaid
flowchart LR
  subgraph fly["Fly.io"]
    REF["trash-refresh<br/>machine started at midnight<br/>performance-2x, 4 GB<br/>kedro run --env fly"]
    CHAT["trash-chat<br/>FastAPI + Claude agent<br/>shared-cpu-2x, 2 GB<br/>stops when idle"]
  end
  GHA["GitHub Actions<br/>cron, 05:00 UTC"] -- "starts" --> REF
  SRC["NYC Open Data<br/>Open-Meteo"] --> REF
  REF -- "overwrites every layer" --> TIG[("Tigris bucket<br/>01_raw, 02_intermediate,<br/>03_model, 04_final, logs")]
  REF -- "reload after the run" --> CHAT
  TIG -- "final layer at start" --> CHAT
  CHAT -- "turn logs, PIN attempts" --> TIG
  USER["Browser<br/>PIN"] <-->|streamed answers| CHAT
  CHAT <--> API["Anthropic API"]
```

| Piece | Where | Detail |
|---|---|---|
| Nightly refresh | `trash-refresh` | Started at midnight New York time by a GitHub Actions cron (`.github/workflows/nightly-refresh.yml`). `scripts/nightly.sh` runs kedro with data through the last complete day (two days back), then calls the chat to reload |
| Chat | `trash-chat` | One machine. It starts on the first visit, loads the final layer, and stops after 10 idle minutes |
| Storage | Tigris (S3-compatible) | Every layer plus the logs. Each refresh replaces the previous data |
| Image | `Dockerfile` | One image for both apps; CPU-only xgboost |

Measured peak memory is about 2.0 GB for the refresh and 1.0 GB for the chat. Setup, secrets, operations and costs are in [docs/DEPLOY.md](docs/DEPLOY.md).

### Pipeline commands

```bash
.venv/bin/kedro run # all four stages
.venv/bin/kedro run --params "data_window.end=$(date -d '2 days ago' +%F)" # with the last complete day as the end
.venv/bin/kedro run --pipelines intermediate,model,final # rebuild without pulling (about 70 s)
.venv/bin/kedro run --nodes ft_snowfall_cm # one feature block
```

### Configuration

All configuration is in `conf/`, read by both the refresh and the chat.

| File | Holds |
|---|---|
| `conf/base/globals.yml` | Where each layer and the logs live (local paths) |
| `conf/base/catalog.yml` | Every dataset, in flow order: raw, intermediate, model, final |
| `conf/base/parameters_insights.yml` | The refresh: data window and sources, places, calendar, metrics with readable names, model features and roles, model settings, `driver_rules` |
| `conf/base/parameters_chat.yml` | The chat: agent and grader models, answer format, logs, tool defaults, web page settings |
| `conf/fly/` | Fly overrides: every layer and the logs in the Tigris bucket, `xgb.n_jobs` |
| `conf/local/` (gitignored) | Local secrets: keys file path, PIN, Tigris and cron credentials |

| Environment | Selected by | Data in |
|---|---|---|
| Local | Default | `data/01_raw` … `data/04_final`, `logs/` |
| Fly | `kedro run --env fly`, or `CONF_ENV=fly` for the chat | `s3://$BUCKET_NAME/...` |

`${env:NAME}` in conf reads an environment variable (a resolver in [src/insights/settings.py](src/insights/settings.py)), and environments merge softly over `base`.

### Layout

| Path | Holds |
|---|---|
| `src/insights/` | The kedro package: `pipeline_registry.py` and `pipelines/raw`, `intermediate` (`aggregates.py`, `features.py`), `model`, `final` |
| `src/chat/` | `conf.py`, `graph.py` (place tree, metrics, links, load checks), `store.py`, `analysis.py`, `model_view.py` (forecasts and attribution), `names.py`, `tools.py`, `agent.py`, `grader.py`, `run.py`, `skills/`, `web/` |
| `conf/` | Configuration, above |
| `scripts/`, `.github/workflows/` | `nightly.sh` (the refresh run), `deploy_refresh.sh` (rebuild the refresh machine) and `nightly-refresh.yml` (the midnight cron that starts it) |
| `Dockerfile`, `fly.toml` | The image and the chat app |
| `notebooks/` | `ml_model.ipynb` (features, validation, driver links, SHAP) and `driver_rules.ipynb` (the analysis behind the business rules) |
| `eval/` | `experiments.yaml`: 18 questions with expected behaviour |
| `docs/` | `DEPLOY.md`, `NOTES.md` (driver research), `images/` (the plots in this README) |
| `data/`, `logs/` | Local data layers and run logs (gitignored) |
