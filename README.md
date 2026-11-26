# Trash Knowledge Graph

A knowledge graph of NYC 311 trash complaints down to the tax block, plus a Claude chat agent that answers questions over it.

**Live:** [trash-chat.fly.dev](https://trash-chat.fly.dev) (PIN required) · **Code:** [ZacharyCosenza/project-trash](https://github.com/ZacharyCosenza/project-trash)

- **The nightly refresh** (`src/insights`, kedro):
  - pulls every source;
  - builds the knowledge-graph tables, from the city down to 28,737 tax blocks and their addresses;
  - scores every block's chance of a call of each type in the next 28 days, explains it with SHAP, and adds blocks up into districts, boroughs and the city (retrained weekly);
  - publishes tables that the chat only looks values up in.
- **The chat** (`src/chat`): a Claude agent that answers questions with tools over the published tables. It runs in the terminal, or as a PIN-locked web page on Fly.io.

It is an analytics tool. Results are numbers against a comparison, and nothing is labelled a problem, on track or off track.

| Section | Covers |
|---|---|
| [1. Data](#1-data) | Sources, coverage and time conventions |
| [2. Knowledge graph](#2-knowledge-graph) | Places and blocks, KPIs, drivers, components, and how the tables are built |
| [3. Model, features and business rules](#3-model-features-and-business-rules) | The block model, features, factor roles, validation, SHAP, business rules, the published scores |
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

  C311 --> KPI["KPIs, block counts,<br/>request-level calls"]
  PLUTO --> BLK["Blocks and addresses<br/>(tax lots by bbl)"]
  CD --> PLACE["District names"]
  REST & BASK --> STATIC["Block traits<br/>(by bbl or nearest lot)"]
  PERM --> BDRV["Block permits<br/>(by bbl)"]
  TON --> DDRV["District tonnage<br/>(monthly)"]
  WX & CAL --> CDRV["City drivers<br/>(weather, holidays, ASP, moving days)"]
```

Every source is pulled in full on each refresh (the `raw` stage) from NYC Open Data's Socrata API and the Open-Meteo archive.

| Source | Dataset | What is used | Feeds |
|---|---|---|---|
| 311 service requests | `erm2-nwe9` | Trash complaint types from 2022-01-01 to the last complete day (two days back; the newest published day is partial), with the tax lot (`bbl`) | KPIs, block counts, sites, request-level calls, prior trends |
| PLUTO | `64uk-42ks` | 858,312 tax lots: address, units, building and floor areas, land use, building class, year built | Blocks, the address directory, block traits |
| DOHMH restaurant inspections | `43nn-pn8j` | Unique restaurants, by `bbl` | Restaurants on the block |
| DSNY litter basket inventory | `8znf-7b2c` | Basket locations, placed on the nearest lot | Baskets on the block |
| DSNY monthly tonnage | `ebb7-mvp5` | Refuse tons by district | Refuse tons per unit |
| DOB NOW approved permits | `rbx6-tga4` | Permits by issue date, by `bbl` | Construction permits |
| Community district boundaries | `5crt-au7u` | Polygons | District names and the valid district list |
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
| Model weeks | Monday to Sunday. The data ends on a Sunday, so the rolling month lines up with the model's last 4 weeks |
| Outlook | The 28 days from the Monday after the data ends |
| Block counts | Last 91 days; districts cover the whole window |
| Request-level calls | Last 28 days |

Schemas, recency, and the target and feature rules are in [docs/DS.md](docs/DS.md).

## 2. Knowledge graph

```mermaid
flowchart LR
  subgraph places["Places"]
    direction BT
    SITE["Site<br/>address of a 311 request"] --> BLOCK["Block<br/>28,737 tax blocks"] --> DIST["District<br/>59 community districts"] --> BORO["Borough<br/>5"] --> CITY["City"]
  end
  KPI["KPI<br/>6 call types"]
  DRV["Driver<br/>13"]
  COMP["Component<br/>ratio parts"]
  KPI -- "counted on (by day)" --> DIST
  KPI -- "counted on, last 13 weeks;<br/>chance of a call, next 28 days" --> BLOCK
  KPI -.->|request-level, last 28 days| SITE
  DRV -- "block traits, permits" --> BLOCK
  DRV -- "tonnage" --> DIST
  DRV -- "weather and calendar" --> CITY
  COMP -- "numerator or denominator" --> DRV
  DRV == "model link: push and direction" ==> KPI
```

Every node connects to at least one KPI. The graph has four kinds of object:

| Object | What it is | Where it lives |
|---|---|---|
| Places | The tree City → Borough → District → Block, with sites (addresses) below blocks | `final_places`, `final_blocks`, `final_sites`, `final_addresses` |
| Metrics | KPIs, drivers and their components, each measured on one level and grain | `parameters_insights.yml` (metrics) |
| Model links | Each factor's typical push on each KPI, with its direction (§3) | `final_driver_links` |
| Bridge | Where and how often each metric is measured, and how it rolls up | The metric definitions below |

### Places

| Level | How many | Holds | Source |
|---|---|---|---|
| Site | 9,580 addresses with requests in the last 28 days; 857,455 lot addresses in the directory | Its recent requests: KPI, descriptor, day, repeat flag | 311 `incident_address`, `bbl`, PLUTO addresses |
| Block | 28,737 | KPI counts by day for the last 13 weeks; traits (units, lots, restaurants, baskets, vacant land, building mix); its chance of a call of each type in the last, current and next 28 days, with each factor's contribution | PLUTO, 311 `bbl`, DOHMH, DSNY, DOB, the model |
| District | 59 | KPI and repeat counts by day, descriptor counts, refuse tonnage; its blocks added up (components, expected blocks, factor effects) | 311 `community_board`, DSNY, its blocks |
| Borough | 5 | Nothing of its own; districts roll up into it | |
| City | 1 | Weather, DSNY holidays, ASP days, moving days | Open-Meteo, calendar rules |

| Placement rule | Detail |
|---|---|
| Requests to districts | By community board, as 311 reports them. About 0.8% have no regular board and are left out |
| Requests to blocks | By the request's tax lot (`bbl`, 90.2%); otherwise the nearest lot within 60 m (9.4%), for counts only. The model learns from `bbl`-placed calls |
| Blocks to districts | The district of most of the block's lots, so block totals can differ slightly from a district's |
| Restaurants, permits | By `bbl`; baskets to the nearest lot |
| Blocks and sites | Tables, not graph nodes; the chat looks up children with precomputed maps |
| Roll-up | Values only roll up. A ratio rolls up its parts, then divides. A metric is never reported below the level it is measured on |

Blocks are named by their two most common streets, for example "Summit Avenue & Ogden Avenue block"; names can repeat (an intersection has four corners), so each block also has an id such as `BX-02524`.

### KPIs

All six are counts of 311 requests, measured by district and day and by block and day, and rolled up by sum; a site has its own counts for the recent window. "Worst" and "best" questions rank districts and boroughs by calls per 1,000 residential units, and blocks and addresses by count, over the rolling month.

| KPI | Complaint types | What the calls are (2025 descriptor shares) | 2025 | 2026 to Nov 15 |
|---|---|---|---|---|
| Dirty condition | Dirty Condition | Trash on street or sidewalk 90%; dog waste, dirt, glass, syringes | 60,583 | 63,839 |
| Illegal dumping | Illegal Dumping | Removal request 89%, chronic dumping 11% | 38,455 | 34,388 |
| Missed collection | Missed Collection | Trash 29%, compost 27%, recycling 27%, bulky 17% | 42,977 | 31,166 |
| Residential disposal | Residential Disposal Complaint | Not secure 33%, not separated 18%, set out too early or late 14%, left at another residence 11%, bin not used 11% | 16,336 | 12,390 |
| Litter basket | Litter Basket Complaint, Litter Basket Request | Overflowing or misused; new or replacement basket | 5,273 | 5,157 |
| Commercial waste | Dumpster Complaint, Commercial Disposal Complaint | Overflowing or blocking dumpster; business waste left out | 3,617 | 3,398 |

### Drivers

Every driver is a factor of the block model. "Lever" means DSNY or the City controls it; "context" means it explains a change but can't be pulled. Static drivers don't change within the data, so they set a block's level.

| Driver | Definition | Level | Grain | Roll-up | Source | Lever or context |
|---|---|---|---|---|---|---|
| Small-building share | Residential units in 1–9 unit buildings ÷ all residential units | Block | Static | Ratio | PLUTO | Context |
| Restaurants | Restaurants per 1,000 residential units (the model uses the count on the block) | Block | Static | Ratio | DOHMH | Context |
| Vacant or industrial land | Vacant or industrial tax lots ÷ all lots | Block | Static | Ratio | PLUTO | Context |
| Litter baskets | Baskets per km² of lot area (the model uses the count on the block) | Block | Static | Ratio | DSNY | Lever |
| Refuse tonnage | Refuse tons per residential unit, last published month (about six weeks back) | District | Month | Sum | DSNY | Context |
| Temperature | Mean daily high at Central Park, previous week (°C) | City | Day | Mean | Open-Meteo | Context |
| Rainfall | Rainfall at Central Park, previous 4 weeks (mm) | City | Day | Sum | Open-Meteo | Context |
| Wind | Mean daily maximum wind, previous week (km/h) | City | Day | Mean | Open-Meteo | Context |
| Snowfall | Snowfall at Central Park, previous week (cm) | City | Day | Sum | Open-Meteo | Context |
| Moving days | Days on the last 2 or first 3 days of a month, in the first week of the 28 days | City | Day | Sum | Calendar rule | Context |
| DSNY holidays | No-collection holidays (New Year, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas) in the 28 days | City | Day | Max | DSNY notices | Lever |
| ASP suspension days | Weekdays with alternate side parking suspended that aren't DSNY holidays, in the 28 days | City | Day | Max | DOT ASP calendars | Lever |
| Construction permits | DOB NOW permits issued on the block, previous 13 weeks | Block | Day | Sum | DOB | Context |

### Components

These exist only as parts of a driver ratio, measured on blocks and summed upward.

| Component | Part of |
|---|---|
| Small-building units, residential units | Small-building share; residential units are also the denominator for calls per 1,000 units |
| Restaurant count | Restaurants |
| Vacant or industrial lots, all lots | Vacant or industrial land |
| Basket count, lot area | Litter baskets |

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
  RAW["raw<br/>full pull of every source"] --> AGG["intermediate<br/>blocks, addresses, calls, sites,<br/>block and district counts, descriptors,<br/>tonnage, context events, calendar,<br/>model inputs"]
  AGG --> TRAIN["train (weekly)<br/>fit, SHAP sample, beeswarms"]
  AGG --> SCORE["score (nightly)<br/>every block x type x period"]
  TRAIN --> SCORE
  AGG --> VAL["validate (manual)<br/>held-out blocks"]
  SCORE --> FINAL["final<br/>KG tables, block and place scores,<br/>driver links, meta"]
  TRAIN --> FINAL
  FINAL --> CHAT["chat<br/>reads final only"]
```

| Stage | Pipeline | Builds | Writes |
|---|---|---|---|
| 1 | `raw` | A full pull of every source in §1 | `raw_*` in `data/01_raw` |
| 2 | `intermediate` | The KG tables (blocks, address directory, places, calls with block and repeat flag, sites, recent calls, block-day and district-day counts, descriptors, monthly tonnage, context events, calendar), the feature map and the model inputs (sorted call and permit keys, weather, calendar, tonnage, block traits) | `int_*` in `data/02_intermediate` |
| 3 | `train` | Fit on a 10% sample, a SHAP sample of 40,000 rows per type, beeswarms. Runs on Mondays or when no model exists | `model`, `model_shap_*` in `data/03_model` |
| 4 | `score` | Chances and factor contributions for every block, type and period (previous month, month, next 28 days) | `model_block_scores` |
| 5 | `final` | Business rules, block and place scores, place explanations, driver links and meta, plus the KG tables the chat reads | `final_*` in `data/04_final` |
| — | `validate` | Three held-out-block splits against the baseline; run by hand after a model change | `model_validation_*` |

## 3. Model, features and business rules

### The model

| Item | Value |
|---|---|
| Algorithm | One pooled XGBoost binary classifier for all six call types |
| Rows | A block, a model week *t* and a call type |
| Target | At least one call of that type on the block in the 28 days from *t* |
| Features | 91, all known before *t* (calendar days in the window are known in advance) |
| Training | A uniform 10% sample of every week from 2023-01-02 to 2026-10-19: 3,431,469 rows. Retrained weekly |
| Scores | Every block's chance for each type in three periods: previous month, month (the last two runs of 4 weeks) and the next 28 days |
| Explanation | SHAP values summed by factor, turned into chance points: `c = σ(m) − σ(m − φ)` |

### Features

Built in [src/insights/pipelines/intermediate/features.py](src/insights/pipelines/intermediate/features.py). Calls and permits are kept as sorted `entity × weeks + week` keys, so any count over any window is two `searchsorted` lookups, and `materialize` builds the feature matrix for any rows on demand. Training streams it through an `xgb.DataIter` into a `QuantileDMatrix`, so it fits in 4 GB.

| Factor | Features |
|---|---|
| Weather | Temperature, rain, wind and snow over the previous week and 4 weeks |
| Calendar | DSNY holidays, ASP days and moving days in the 28 days from *t* and in its first week |
| Construction permits | On the block and in its neighbourhood (the 3 × 3 150 m cells around it), previous 13 weeks |
| Refuse tonnage | The district's tons per unit, latest published month |
| Block traits | Small-building share, vacant or industrial land, restaurants (block and neighbourhood), baskets |
| Size and land use | 25 traits: units, lots, buildings, floor areas by use, building-type shares, tallest building, year built, cell density |
| Prior trends | Calls of the row's type and of other types on the block (1, 4, 13, 52 weeks and weeks since the last), in its cell and neighbourhood, and in its district |
| Call type, time of year | One-hot type; month and week of year |

**To add a driver:** write its function, add it to `FEATURE_BLOCKS`, and map its features in `parameters_insights.yml` (model_features).

### Factor roles

Every factor has one role, which sets how the chat words it. The chat states factors as causes and never mentions a model.

| Role | Factors | How the chat words it |
|---|---|---|
| Driver | Weather, DSNY holidays, ASP days, moving days, refuse tonnage, permits | A condition in the period that raised or lowered the chance: chance points for a block, blocks expected to get a call for a place |
| Baseline | Small-building share, restaurants, vacant or industrial land, baskets, size and land use | **Typical conditions of the block**: why its chance is higher or lower ("due to"), with its value against the median block in its district. Never a change, never "adds" |
| Prior trend, call type | Recent calls on the block and around it; the call type | Never shown: a KPI's own history doesn't explain it |
| Season | Time of year | The time of year |

### Validation

Three splits each hold out 20% of blocks. The model trains on the other blocks and is scored on the held-out blocks in 13 test weeks, against a baseline that ranks blocks by their calls of the same type in the previous 13 weeks. Average precision rewards ranking the blocks that do get a call at the top; higher is better.

| Call type | Base rate | Average precision: model | Baseline | Top 200 blocks with a call: model | Baseline |
|---|---|---|---|---|---|
| Dirty condition | 11.1% | **0.427** | 0.386 | **62.8%** | 58.6% |
| Illegal dumping | 7.3% | **0.255** | 0.217 | **37.0%** | 33.3% |
| Missed collection | 8.4% | **0.236** | 0.207 | **34.5%** | 31.5% |
| Residential disposal | 3.0% | **0.181** | 0.149 | **22.6%** | 20.6% |
| Litter basket | 1.0% | **0.096** | 0.063 | **8.8%** | 7.3% |
| Commercial waste | 0.9% | **0.103** | 0.074 | **8.4%** | 7.2% |

![Held-out blocks: model against the baseline](docs/images/validation.png)

The model beats the baseline for every call type, by 10–52% in average precision. Chances are calibrated: summed over held-out blocks they come within 2–10% of the blocks that got a call each week, which is what lets places add up their blocks.

### Driver links

`final_driver_links` gives each shown factor's link to each KPI:

| Field | Meaning |
|---|---|
| Typical push | Mean of \|c / (p − c)\| over a SHAP sample of training weeks: how much the factor usually moves a block's chance, as a percent of the chance without it |
| Direction | `+` if higher values raise the chance, `-` if they lower it, otherwise mixed (drivers only) |

![Typical push on a block's chance by factor and call type](docs/images/drivers_by_call_type.png)

Prior trends carry most of each prediction and are left out of this chart. Among the factors the chat shows:

| Factor | Typical push | Strongest on |
|---|---|---|
| Size and land use of the block | 26–38% | Every type, most for commercial waste and litter baskets |
| Time of year | 8–10% | Every type |
| Temperature | 2–5% (warmer raises) | Litter baskets, dirty condition |
| Litter baskets | 10% for litter baskets, 1–3% otherwise | Litter baskets |
| Restaurants | 4% for commercial waste | Commercial waste, litter baskets |
| Refuse tonnage | 1.5–2.5% (more tonnage lowers) | Litter baskets, missed collection |
| Calendar (holidays, ASP days, moving days) | Under 0.5% | Missed collection |

### SHAP by call type

Each feature's SHAP values over the SHAP sample. Colour shows the feature's value; position shows the push on the log-odds of a call.

| | |
|---|---|
| ![Dirty condition](docs/images/shap_dirty_condition.png) | ![Illegal dumping](docs/images/shap_illegal_dumping.png) |
| ![Missed collection](docs/images/shap_missed_collection.png) | ![Residential disposal](docs/images/shap_residential_disposal.png) |
| ![Litter basket](docs/images/shap_litter_basket.png) | ![Commercial waste](docs/images/shap_commercial_waste.png) |

### Business rules: which contributions are surfaced

Every contribution stays in the block scores. The `final` stage marks it surfaced only if it is:
1. **Contributing:** its relative push is at least `min_effect_pct`, 1%, about the median of all driver and baseline contributions.
2. **Logical,** for factors with a rule:

| Factor | Rule | Why |
|---|---|---|
| Moving days, DSNY holidays, ASP days, permits | **Present** in the period and pushing their **logical direction**: holidays down; moving days, ASP days and permits up | Absence pushes too, and absence isn't a reason |
| Snowfall | Present: up only up to 10 cm, down above | Moderate snow delays pickups; heavy snow suspends collection and reporting |
| Temperature, rainfall, wind | **Unusual:** below about the 20th or above the 80th percentile of weekly values | Effects concentrate in cold or hot weeks; rain and wind are under review (see [docs/DS.md](docs/DS.md)) |
| Refuse tonnage | Unusual, and up only when high | The only logical direction |
| Small-building share, restaurants, vacant or industrial land, baskets | **Matches the block's level:** a push up only if the block has more than the median block in its district, a push down only if less | Says a block is high because of something it has more of |
| Size and land use | Contributing only | |

| How the chat applies the rules | |
|---|---|
| A block | Its surfaced contributions, as raising and lowering lists in chance points |
| A district, borough or the city | Surfaced contributions summed over its blocks, as expected blocks; a factor is named if it adds or removes at least 0.5 |
| A change between periods | The factor must pass in either period. A factor with a direction must also be present now, and the change must go its way, so the rebound after a holiday isn't credited to the holiday. Typical conditions never explain a change |
| Time of year | Always kept |

The rules and thresholds are in `parameters_insights.yml` (driver_rules); the analysis is in [notebooks/block_rules.ipynb](notebooks/block_rules.ipynb).

### The published scores

| Table | Rows | Holds |
|---|---|---|
| `final_block_scores` | 517,266 | Per block, type and period: chance, calls, and each shown factor's contribution, surfaced flag and value |
| `final_place_scores` | 1,170 | Per district, borough and city, type and period: blocks, blocks expected to get a call (the sum of chances), blocks that got one |
| `final_place_explain` | 19,500 | Per place, type, view (level or change, this month or next) and factor: expected blocks added or removed, and blocks pushed |
| `final_driver_links` | 90 | Per factor and type: typical push, direction, rank |

## 4. Chat

### How it answers

Short and plain, in at most three sentences: what is happening, with its measure and the comparison, then why. Blocks are named by their streets, districts by neighbourhood. Two answers from the latest eval:

> The Summit Avenue and Ogden Avenue block in Highbridge/Concourse (Bronx 4) has the most illegal dumping calls in the Bronx this month, with 13 calls, which is 27.14 per 1,000 residential units. That is far above the median block in its district, which has 0 calls per 1,000 units. This is due to its typical conditions: 479 residential units against 309 for the median block in its district, and 2 litter baskets against 1.

> About 602 of Brooklyn's 7,598 blocks are expected to get a missed collection call in the next 28 days, compared with 665 expected over the last 4 weeks, when 619 blocks did get a call. The drop comes from the time of year, which removes about 15 expected blocks, and from rainfall (47.3 mm at Central Park over the previous 4 weeks), which removes about 9. Rain changes how well bags hold up on the curb and how much time people spend outdoors.

| Rule | Detail |
|---|---|
| Direction | Every explanation comes as `raising` and `lowering` lists; the answer uses only the one that matches the question |
| What lies ahead | A block's chance of a call in the next 28 days; for a district, borough or the city, the blocks expected to get a call and its most likely blocks. "How many calls next week" gets a plain count outlook: last week and the 4-week weekly average |
| Conditions in the period | Come with their value, their size (chance points for a block, expected blocks for a place) and how they changed (`value_change`) |
| Typical conditions | Come with the block's value against the median block in its district, worded "due to", with no size |
| Reasons | Each factor has a short reason (`explains` in `parameters_insights.yml`) |
| Left out | A KPI's prior or rolling history, earlier windows unless the question asks about a change, rival places or blocks for a "worst" question, quotation marks, any mention of a model, the word "risk" |
| Style editor | A second pass rewrites every answer to these rules and streams it; a check repairs any answer with quotes, "model", "predicted", "risk" or "typical volume" |

The agent runs `claude-sonnet-5-5`; the eval grader runs `claude-opus-5-5`.

### Tools

| Tool | What it does |
|---|---|
| `load_skill(name)` | Loads a workflow; always the first call |
| `describe_schema()` | Levels, KPIs, drivers and roles, comparison periods, the outlook periods and accuracy on held-out blocks |
| `find_metrics(text)` | Maps a phrase ("dumping", "missed pickup", "snow") to a KPI or driver |
| `describe_metric(metric)` | For a KPI: complaint types, descriptors, coverage, known breaks and its drivers by typical push. For a driver: grain, roll-up and the KPIs it moves |
| `find_entities(name, type, scope)` | Finds a district or borough by name, neighbourhood or code ("Bushwick", "BK 4"), or blocks by streets ("Ogden Ave and Woodycrest Ave") or id ("Brooklyn block 3212") |
| `get_entity(entity_id)` | Where a place, block or site sits and its typical conditions; for a block, traits against the median block in its district, its chance of each call type and its recent calls |
| `locate_address(address)` | Finds an address in the lot directory (or the nearest listed house number), its block and district, and any sites with recent requests |
| `get_metric_series(entity, metric, start, end, grain)` | A KPI or driver over time, optionally by descriptor |
| `compare_kpi(entity, kpi, period, end_date)` | Rolling week or month against the one before, and calls per 1,000 units |
| `rank_entities_by_change(kpi, level, scope, period, by)` | Districts, boroughs or blocks ranked by change, rate or count; sites ranked inside a scope for the recent window |
| `rank_blocks_by_chance(kpi, scope, n)` | The blocks most likely to get a call in the next 28 days, and the blocks expected to get one |
| `diagnose_entity(entity, kpi, period, end_date)` | Explains a change (`change_explained`) or a level against peers (`level_explained`): a block against the blocks in its district, a district against its borough |
| `get_forecast(entity, kpi, view)` | The next 28 days for a block or place, with the conditions behind it and the plain count outlook |
| `list_drivers(kpi or driver, entity, period)` | What raises a KPI in a place or block this month or over the next 28 days, or where a driver raises calls most (districts, or blocks in a district) |
| `list_requests(entity, kpi, start, end, n)` | Request-level calls in the recent window: descriptors, top sites, repeat share, a sample |
| `list_context_events(entity, start, end)` | DSNY holidays, ASP days, snow, heavy rain and heat days, and 311 data breaks |

### Skills

| Skill | Use for | Main tools |
|---|---|---|
| summarize-changes | "What changed this week?" | `rank_entities_by_change`, `compare_kpi` |
| locate | "Where is dumping up?", "the worst block in the Bronx", from boroughs to blocks and addresses | `rank_entities_by_change`, `find_entities` |
| explain-drivers | Why a KPI rose, fell or is high; what pushes it; where a driver raises calls; holidays and storms | `diagnose_entity`, `list_drivers`, `describe_metric`, `list_context_events` |
| forecast-next-month | "Which blocks are most likely to get calls?", "What is expected next month?", "How many calls next week?" | `rank_blocks_by_chance`, `get_forecast`, `list_drivers` |
| drill-to-address | "What is going on at this address or on this block?" | `locate_address`, `get_entity`, `list_requests` |
| entity-lookup | Where a place or block sits, its building mix, restaurants and baskets | `get_entity`, `find_entities`, `locate_address` |
| trust-and-lineage | Definitions, sources, freshness, accuracy and known breaks | `describe_metric`, `describe_schema` |

### The web page

[src/chat/web/](src/chat/web/) serves a chat page in NYC blue and orange.

| Feature | Detail |
|---|---|
| PIN | Locked behind a PIN (`CHAT_PIN`); 3 wrong PINs lock an IP out for 24 hours |
| Streaming | Shows progress lines while the agent works ("Finding the likeliest blocks"), then streams the answer |
| Conversations | Keeps the last 6 turns per browser; Reset starts a new conversation |
| Concurrency | Several visitors can chat at once |
| Logs | One JSON file per turn under `logs/chat/<date>/`: question, draft and final answer, tool calls, tokens, cost and time |

### Running it and the eval

```bash
.venv/bin/python -m chat.web # the web page on http://127.0.0.1:8080 (set PORT to change)
.venv/bin/python -m chat.run --chat # multi-turn chat in the terminal (--trace shows tool calls)
.venv/bin/python -m chat.run --ask "Which blocks in Bushwick are most likely to get dumping calls?" # one ungraded question
.venv/bin/python -m chat.run # the eval: eval/experiments.yaml through the agent and grader
.venv/bin/python -m chat.run --only 4 7 # selected questions
```

The API key comes from `ANTHROPIC_KEY`, or locally from the keys file named in `conf/local/parameters_local.yml`.

### Validation

The eval ([eval/experiments.yaml](eval/experiments.yaml)) has 21 questions at place, block and address level, each with the expected answer written from the tool outputs. The agent (`claude-sonnet-5-5`) answers each one. A grader (`claude-opus-5-5`) then marks it pass or fail: is it correct and complete, is it grounded in the tool results, and does it follow the answer style? Skill routing is checked in code. The latest full run, the first on the block model:

| Skill | Example question | Questions | Passed |
|---|---|---|---|
| summarize-changes | What changed the most this week? | 1 | 1 |
| locate | What is the worst block for illegal dumping in the Bronx this month? | 4 | 4 |
| explain-drivers | Why is illegal dumping so high in East New York compared with other Brooklyn districts? | 6 | 3 |
| forecast-next-month | Which blocks in Bushwick are most likely to get illegal dumping calls next month? | 5 | 3 |
| drill-to-address | What's going on at the Ogden Avenue and Woodycrest Avenue block in Highbridge? | 2 | 1 |
| entity-lookup | Which district does 1234 Broadway fall in, and has it had trash complaints recently? | 1 | 1 |
| trust-and-lineage | How many rat complaints were there in Harlem last month? (declines: not a trash KPI) | 2 | 2 |
| **Total** | | **21** | **15** |

| Measure | Result |
|---|---|
| Answers passed | 15 of 21 |
| Skill routed correctly | 20 of 21 |
| Tool calls per question | 2.9 on average; no tool errors in 60 calls |
| Time per question | 5.7 s median, 10.3 s at most |
| Cost per question | $0.061 for the agent, plus $0.017 for the grader |

All six misses were about answer style, not numbers: four named a factor pushing against the direction asked, or added a rival block or an earlier chance the question didn't ask for, and two left out a short reason or claimed a link the tools didn't give. The house style was tightened after this run (no factor named for the opposite direction, no runner-up or same-named block), and one expectation that wrongly required a single direction for "what drives missed collection" was fixed; neither change has been re-run yet. In partial re-runs while the block questions were being written, each of the 21 questions passed at least once. Each question was run once, and the grader hasn't been checked against human labels.

On load, the chat checks the graph and refuses to start if:
- a place has two parents, or a block or site points at an unknown district or block;
- a driver has no feature or no link to any KPI;
- a feature is mapped twice;
- the links disagree with the feature map.

## 5. Engineering and deployment

### Architecture

```mermaid
flowchart LR
  subgraph fly["Fly.io"]
    REF["trash-refresh<br/>machine started at midnight<br/>performance-2x, 4 GB<br/>scripts/nightly.sh"]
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
| Nightly refresh | `trash-refresh` | Started at midnight New York time by a GitHub Actions cron (`.github/workflows/nightly-refresh.yml`). `scripts/nightly.sh` runs `raw` and `intermediate` with data through the last complete day (two days back), `train` on Mondays or when no model exists, `validate` when no validation summary exists, then `score` and `final`, and calls the chat to reload |
| Chat | `trash-chat` | One machine. It starts on the first visit, loads the final layer, and stops after 10 idle minutes |
| Storage | Tigris (S3-compatible) | Every layer plus the logs. Each refresh replaces the previous data |
| Image | `Dockerfile` | One image for both apps; CPU-only xgboost |

Measured locally with 2 threads, as on Fly:

| Stage | Time | Peak memory |
|---|---|---|
| `raw` | 9 min 41 s | 1.6 GB |
| `intermediate` | 50 s | 1.9 GB |
| `train` (Mondays) | 8 min | 2.4 GB |
| `score` | 5 min 32 s | 0.9 GB |
| `final` | 10 s | 1.1 GB |
| `validate` (by hand) | 9 min 43 s | 1.9 GB |
| Chat at start | | 0.95 GB |

A night takes about 16 minutes, or 24 with training, and the 4 GB refresh machine has headroom. [docs/DEPLOY.md](docs/DEPLOY.md) has diagrams of the deployment and the code in the image, a one-time start-up guide, and a maintenance guide (daily checks, code changes, routine tasks, troubleshooting, costs), with what each command does and why.

### Pipeline commands

```bash
.venv/bin/kedro run # raw, intermediate, score, final (the default; needs a trained model)
.venv/bin/kedro run --pipelines train # retrain on the current inputs
.venv/bin/kedro run --pipelines validate # held-out-block validation after a model change
.venv/bin/kedro run --pipelines intermediate,score,final # rebuild without pulling
.venv/bin/kedro run --pipelines final # republish final tables and business rules only
sh scripts/nightly.sh # what the refresh machine runs, with the date window and the train and validate checks
```

### Configuration

All configuration is in `conf/`, read by both the refresh and the chat.

| File | Holds |
|---|---|
| `conf/base/globals.yml` | Where each layer and the logs live (local paths) |
| `conf/base/catalog.yml` | Every dataset, in flow order: raw, intermediate, model, final |
| `conf/base/parameters_insights.yml` | The refresh: data window and sources, places, blocks, calendar, metrics with readable names, model features and roles, `block_model`, `xgb`, `validation`, `driver_rules` |
| `conf/base/parameters_chat.yml` | The chat: agent and grader models, answer format, logs, tool defaults (block rate threshold, minimum expected blocks), peer levels, web page settings |
| `conf/fly/` | Fly overrides: every layer and the logs in the Tigris bucket, `xgb.nthread: 2` |
| `conf/local/` (gitignored) | Local secrets: keys file path, PIN, Tigris and cron credentials |

| Environment | Selected by | Data in |
|---|---|---|
| Local | Default | `data/01_raw` … `data/04_final`, `logs/` |
| Fly | `kedro run --env fly`, or `CONF_ENV=fly` for the chat | `s3://$BUCKET_NAME/...` |

`${env:NAME}` in conf reads an environment variable (a resolver in [src/insights/settings.py](src/insights/settings.py)), and environments merge softly over `base`.

### Layout

| Path | Holds |
|---|---|
| `src/insights/` | The kedro package: `pipeline_registry.py` and `pipelines/raw`, `intermediate` (`blocks.py`, `aggregates.py`, `features.py`), `model` (train, score, validate), `final` |
| `src/chat/` | `conf.py`, `graph.py` (place tree, blocks, sites, metrics, links, load checks), `store.py`, `analysis.py`, `model_view.py` (block scores, place roll-ups, forecasts), `names.py`, `tools.py`, `agent.py`, `grader.py`, `run.py`, `skills/`, `web/` |
| `conf/` | Configuration, above |
| `scripts/`, `.github/workflows/` | `nightly.sh` (the refresh run), `deploy_refresh.sh` (rebuild the refresh machine) and `nightly-refresh.yml` (the midnight cron that starts it) |
| `Dockerfile`, `fly.toml` | The image and the chat app |
| `notebooks/` | `block_model.ipynb` (features, validation, calibration, driver links, SHAP) and `block_rules.ipynb` (the analysis behind the business rules) |
| `eval/` | `experiments.yaml`: 21 questions with expected behaviour |
| `docs/` | `DS.md` (data, target and feature rules), `DEPLOY.md` (deployment), `images/` (the plots in this README) |
| `data/`, `logs/` | Local data layers and run logs (gitignored) |
