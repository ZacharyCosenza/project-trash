# Data science reference: data, knowledge graph, targets and features

This document covers the data behind the block model, the knowledge graph built from it, and the model's target and features. It also covers the business rules that decide which effects the chat may cite. Rules live in [conf/base/parameters_insights.yml](../conf/base/parameters_insights.yml); the code that applies them is in `src/insights/pipelines/`. Counts below are from the local build, with data through 2026-11-15.

| Section | Covers |
|---|---|
| [1. Data](#1-data) | Sources, how current each one is, calendar rules, the date windows, schemas, and how records are placed on blocks and districts |
| [2. Knowledge graph](#2-knowledge-graph) | Places, KPIs, drivers and components, naming, how the tables are built, and the published tables |
| [3. Target variable rules](#3-target-variable-rules) | What the target is, how it is built, and its known quirks |
| [4. Feature rules](#4-feature-rules) | How every feature is built and timed, how effects are measured, driver links and SHAP, and which effects may be surfaced |

## 1. Data

### Sources and recency

Every source is pulled in full on each nightly refresh. NYC Open Data sources come from the Socrata API (`https://data.cityofnewyork.us/resource/<id>`).

| Source | Dataset | What we pull | How often the publisher updates | Rows (local) |
|---|---|---|---|---|
| 311 service requests | `erm2-nwe9` | The 8 trash complaint types, created from 2022-01-01 to the data end, with `bbl` (tax lot) | Daily, around 9:40 pm New York time; the newest day is only partly filled | 781,149 |
| PLUTO tax lots | `64uk-42ks` | Every tax lot: address, district, units, building and floor areas, land use, building class, year built, location | A few releases a year | 858,312 |
| DOHMH restaurant inspections | `43nn-pn8j` | One row per restaurant (`camis`) with its `bbl` and location | Daily | 31,518 |
| DSNY litter basket inventory | `8znf-7b2c` | Every basket's location | Periodically | 20,220 |
| DSNY monthly tonnage | `ebb7-mvp5` | Tons collected by district and month, from 2022 | Monthly, a few days after the month ends | 3,422 |
| DOB NOW approved permits | `rbx6-tga4` | Permits issued from 2022-01-01 to the data end, with `bbl` | Daily | 783,168 |
| Community districts | `5crt-au7u` | District polygons (GeoJSON) | Rarely | 71 shapes: the 59 districts plus 12 joint-interest areas such as parks, which are dropped |
| Open-Meteo archive | Central Park (40.7812, −73.9665) | Daily high temperature, rain, snow and maximum wind, in New York time | Daily | One row per day |
| DOF tax block outlines | `akq4-haa2` | One polygon per tax block part (`boro`, `block`, geometry), for the page's map only | Periodically (Digital Tax Map) | 33,298 parts: 28,736 of our 28,737 blocks have an outline |
| Calendar rules | `parameters_insights.yml` (calendar) | DSNY holidays, ASP suspension days, moving days | Lunar and religious ASP dates are added by hand each year | |

PLUTO, restaurants and baskets are snapshots: the current state is applied to every week, so block traits don't change over time in the model.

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

### Calendar rules

The calendar (`calendar` in `parameters_insights.yml`) is written as rules, so it works for any year:

| Kind | Written as | Example |
|---|---|---|
| Fixed | Month and day, optionally moved off a weekend (`observed`) | 07-04 |
| Floating | Nth weekday of a month | 4th Thursday of November |
| Easter-based | Offset from Easter | Good Friday |
| Lunar and other religious days | A dated list, extended each year | Eid, Passover, Lunar New Year, Diwali |

DSNY holidays are the no-collection days (New Year, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas). ASP days are weekdays with alternate side parking suspended that aren't DSNY holidays. Moving days are the last 2 and first 3 days of each month.

### Date windows

| Window | Rule | Why |
|---|---|---|
| Data start | 2022-01-01 (`data_window.start`) | Gives a year of history before the first training week |
| Data end | Two days before the run, in New York time (set by `scripts/nightly.sh`) | The newest published day is partial: on one check, 4,022 calls against the usual 10,000–11,000. Two days back is the last complete day |
| Model weeks | Monday to Sunday, from 2022-01-03 (`block_model.first_week`) | A stable grain that smooths the weekday filing pattern |
| Training weeks | From 2023-01-02 (`block_model.train_from`) to the last week whose 28 days are complete (2026-10-19 in this build) | Every row has 52 weeks of history and a complete label |
| Scored periods | `previous_month` and `month`: the last two runs of 4 model weeks; `next`: the 28 days from the week after the data | What the chat explains and forecasts. In this build: 2026-09-21 to 10-18, 2026-10-19 to 11-15, 2026-11-16 to 12-13 |
| Block counts | The last 91 days (`kg_tables.block_calls_days`) | Block-level counts for the chat; districts keep the whole window |
| Request-level calls | The last 28 days (`kg_tables.site_calls_days`) | Address-level detail is kept for the recent window only |
| Calendar horizon | 35 days past the data end (`kg_tables.calendar_horizon_days`) | Holidays, ASP days and moving days are known for the whole next period |
| Chat comparisons | A rolling week (7 days) or month (28 days) ending on the latest day, against the window of the same length just before. A dated question moves the end date | There is no year-long baseline anywhere |
| Whole weeks | Comparison windows are whole multiples of 7 days | Filing follows the work week: five KPIs run 21–35% lower on Saturdays, and missed collection runs from 0.44 of average on Monday to 1.34 on Friday. The data ends on a Sunday, so the rolling month lines up with the model's last 4 weeks |

### Schemas

**Raw tables** (`data/01_raw`, or `01_raw/` in the bucket):

| Table | Columns kept | Key |
|---|---|---|
| `raw_311_calls` | `unique_key`, `created_date`, `complaint_type`, `descriptor`, `community_board`, `latitude`, `longitude`, `incident_address`, `bbl` | `unique_key` |
| `raw_pluto` | `bbl`, `cd`, `address`, `landuse`, `bldgclass`, `unitsres`, `unitstotal`, `numfloors`, `numbldgs`, `lotarea`, `bldgarea`, `comarea`, `resarea`, `retailarea`, `officearea`, `yearbuilt`, `lottype`, `latitude`, `longitude` | `bbl` |
| `raw_restaurants` | `camis`, `latitude`, `longitude`, `community_board`, `bbl` | `camis` |
| `raw_baskets` | `baskettype`, `latitude`, `longitude` | one row per basket |
| `raw_tonnage` | `month`, `borough`, `communitydistrict`, `refusetonscollected` (others ignored) | borough, district, month |
| `raw_permits` | `job_filing_number`, `work_type`, `filing_reason`, `issued_date`, `latitude`, `longitude`, `community_board`, `bbl` | one row per permit |
| `raw_weather` | `time`, `temperature_2m_max`, `precipitation_sum`, `snowfall_sum`, `wind_speed_10m_max` | day |
| `raw_districts` | Polygon and `boro_cd` per community district | `boro_cd` |

**Blocks** (`int_blocks`, published as `final_blocks`): one row per tax block, 28,737 in all.

| Column | Meaning |
|---|---|
| `block_idx`, `block_code`, `block_id` | Integer index, `bbl // 10000`, and the readable id such as `BK-03212` |
| `district` | The most common community district of its lots |
| `name`, `streets` | Its two most common streets (from lot addresses), and every street on it for search |
| `lat`, `lon`, `cell` | Centroid of its lots, and its 150 m grid cell |
| Components | `residential_units`, `small_bldg_units`, `lots`, `vacant_industrial_lots`, `restaurant_count`, `litter_basket_count`, `area_km2` (lot area); districts, boroughs and the city sum these |
| `t_*` | The 25 block traits behind the size and land use features (§4) |

**Model inputs** (`int_block_inputs`, a pickle): there is no row-per-feature table. Calls and permits are stored as sorted `entity × weeks + week` keys, so any count over any window is two `searchsorted` lookups. `materialize(inputs, feature_map, block, week, kpi)` builds the float32 feature matrix for any list of rows, and refuses a column order that disagrees with the feature map.

**Block scores** (`model_block_scores`, published as `final_block_scores`): 517,266 rows, one per block, call type and scored period.

| Column | Meaning |
|---|---|
| `period`, `period_start`, `period_end`, `kpi`, `block_idx` | Where and when |
| `margin`, `chance` | Log-odds and the chance of at least one call in the 28 days |
| `had_call`, `calls` | For past periods, whether a call with a tax lot came, and how many |
| `c_<factor>`, `s_<factor>` | Each shown factor's contribution in chance terms (§4) and whether the rules surface it |
| `v_<feature>` | The value of each rule's feature |

### Placement rules

| Record | Placed by | Rule |
|---|---|---|
| 311 request, district | Its `community_board` text, such as `05 BROOKLYN` | The same field 311 reports by. "Unspecified" boards and joint-interest areas such as parks are dropped (about 0.8% of requests) |
| 311 request, block | Its `bbl` (90.2%); without one, the nearest lot within 60 m (9.4%); otherwise none (0.4%) | Only `bbl`-placed calls are model labels, as validated; nearest-lot calls count in the chat's block totals |
| Block, district | The most common `cd` of its lots | So block totals can differ slightly from a district's (calls follow the community board) |
| Restaurant, permit | Its `bbl` | |
| Basket | The nearest lot within 60 m (a k-d tree on lot coordinates) | Baskets have no `bbl` |
| Tonnage | Its `borough` and `communitydistrict` | |
| Weather and calendar | The whole city | One value per day |
| Site (address) | The request's block and district | `site_id` is the upper-cased address plus the district, or the location rounded to 4 decimals if there's no address |
| Address directory | Every PLUTO lot address (857,455) with its block | So any address can be located, with or without requests |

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
| Model links | Each factor's typical push on each KPI, with its direction (§4) | `final_driver_links` |
| Bridge | Where and how often each metric is measured, and how it rolls up | The metric definitions below |

### Places

| Level | How many | Holds | Source |
|---|---|---|---|
| Site | 9,580 addresses with requests in the last 28 days; 857,455 lot addresses in the directory | Its recent requests: KPI, descriptor, day, repeat flag | 311 `incident_address`, `bbl`, PLUTO addresses |
| Block | 28,737 | KPI counts by day for the last 13 weeks; traits (units, lots, restaurants, baskets, vacant land, building mix); its chance of a call of each type in the last, current and next 28 days, with each factor's contribution | PLUTO, 311 `bbl`, DOHMH, DSNY, DOB, the model |
| District | 59 | KPI and repeat counts by day, descriptor counts, refuse tonnage; its blocks added up (components, expected blocks, factor effects) | 311 `community_board`, DSNY, its blocks |
| Borough | 5 | Nothing of its own; districts roll up into it | |
| City | 1 | Weather, DSNY holidays, ASP days, moving days | Open-Meteo, calendar rules |

- **Blocks and sites are tables, not graph nodes.** The chat looks up their children with precomputed maps (`src/chat/graph.py`).
- **Values only roll up.** A ratio rolls up its parts, then divides. A metric is never reported below the level it is measured on.
- **Block names.** A block is named by its two most common streets, for example "Summit Avenue & Ogden Avenue block". Names can repeat (an intersection has four corners), so each block also has an id such as `BX-02524`.

Placement of records on places is in §1 (Placement rules).

### KPIs

All six are counts of 311 requests, measured by district and day and by block and day, and rolled up by sum; a site has its own counts for the recent window. Their complaint types, descriptors and yearly volumes are in §3. "Worst" and "best" questions rank districts and boroughs by calls per 1,000 residential units, and blocks and addresses by count, over the rolling month.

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
| DSNY holidays | No-collection holidays in the 28 days | City | Day | Max | DSNY notices | Lever |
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

Each id has a `name` in `parameters_insights.yml`. The chat shows only names and accepts names or ids at the tool boundary ([src/chat/names.py](../src/chat/names.py)), so the agent never sees an internal id. The mapping comes from the prefixes, so adding a KPI or feature needs no code change there.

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

### Published tables

The chat reads only the final layer. Besides the KG tables copied from `intermediate`, `final` publishes:

| Table | Rows | Holds |
|---|---|---|
| `final_block_scores` | 517,266 | Per block, type and period: chance, calls, and each shown factor's contribution, surfaced flag and value |
| `final_place_scores` | 1,170 | Per district, borough and city, type and period: blocks, blocks expected to get a call (the sum of chances), blocks that got one |
| `final_place_explain` | 19,500 | Per place, type, view (level or change, this month or next) and factor: expected blocks added or removed, and blocks pushed |
| `final_driver_links` | 90 | Per factor and type: typical push, direction, rank |
| `final_meta` | | The run's refresh time (`refreshed_at`, UTC), windows, scored periods, sizes and validation summary |
| `final_district_shapes` | 59 | District outlines for the chat's maps, simplified by `kg_tables.district_shape_simplify_deg` (0.0006°, about 50 m) to 61 KB of GeoJSON |
| `final_block_shapes` | 28,736 | Block outlines for the page's map: a block's parts merged, simplified by `blocks.shapes.simplify_deg` (0.00002°, about 2 m) and stored as integer coordinate deltas (2.2 MB, 0.72 MB gzipped) |

## 3. Target variable rules

### The target

One binary label per block, model week *t* and call type: **at least one call of that type on the block in the 28 days from *t*** (`block_model.horizon_weeks: 4`). One pooled classifier covers all six types; a one-hot call-type feature tells them apart.

| Call type | Complaint types | What the calls are (2025 descriptor shares) | Calls 2022 / 2023 / 2024 / 2025 / 2026 to Nov 15 | Base rate (validation weeks) |
|---|---|---|---|---|
| Dirty condition | Dirty Condition | Trash on street or sidewalk 90%; dog waste, dirt, glass, syringes | 42,051 / 49,031 / 58,552 / 60,583 / 63,839 | 11.1% |
| Illegal dumping | Illegal Dumping | Removal request 89%, chronic dumping 11% | 28,730 / 34,746 / 38,166 / 38,455 / 34,388 | 7.3% |
| Missed collection | Missed Collection | Trash 29%, compost 27%, recycling 27%, bulky 17% | 55,437 / 55,769 / 32,923 / 42,977 / 31,166 | 8.4% |
| Residential disposal | Residential Disposal Complaint | Not secure 33%, not separated 18%, set out too early or late 14%, left at another residence 11%, bin not used 11% | 7,831 / 13,169 / 11,965 / 16,336 / 12,390 | 3.0% |
| Litter basket | Litter Basket Complaint, Litter Basket Request | Overflowing or misused; new or replacement basket | 4,172 / 5,347 / 5,153 / 5,273 / 5,157 | 1.0% |
| Commercial waste | Dumpster Complaint, Commercial Disposal Complaint | Overflowing or blocking dumpster; business waste left out | 3,137 / 5,932 / 5,089 / 3,617 / 3,398 | 0.9% |

### How the target is built

| Rule | Detail | Why |
|---|---|---|
| Unit | Requests created (`created_date`) on the block in [*t*, *t* + 28 days) | The volume of reports, not of resolved problems |
| Binary, not a count | Most block-weeks have no call; counts are sparse and dominated by a few blocks | A chance of a call is what "where next" needs, and chances add up to expected blocks for any place |
| 28 days | Chosen in the block experiments, which tested 7 and 28 days | A month gives a block enough calls to rank, and matches the chat's rolling month |
| Labels | `bbl`-placed calls only | Nearest-lot placement is for display, not for training |
| Incomplete windows | Weeks whose 28 days run past the data end have no label (`NaN`) | Only complete windows train or validate |
| Sampling | A uniform 10% of block × week × type rows (`block_model.sample_rate`), the same share for every type | 3,431,469 training rows. 20% gave the same accuracy, and 10% keeps training within 4 GB. Weighted negative sampling hurt the ranking, so it isn't used |

### Known quirks

| Call type | Quirk | How it's handled |
|---|---|---|
| All | Complaints measure reporting as well as conditions | Stated as a caveat; the chat never calls a level a problem |
| All | Five call types run 21–35% lower on Saturdays | Whole-week windows absorb it |
| Missed collection | Can only be filed from 8 am the day after collection, and not for days DSNY suspends collection, so it collapses after holidays and snow. Volume fell by 40% in 2024 | Holiday and snow features with direction rules (§4); prior-trend features follow the level |
| Residential disposal | 311 added the descriptors "Waste Not Separated" and "Bin Not Used" on 2025-04-01 | Recorded as a data break that the chat mentions |
| Litter basket | 36% of calls have no `bbl` (baskets sit on corners and sidewalks) | Fewer labels; the nearest lot carries them in the chat |
| Litter basket, commercial waste | Base rates of about 1% | Their average precision is low in absolute terms; compare with the baseline |

### Repeat flag

A request is a **repeat** if the same site had a request of the same call type in the 28 days before. It feeds the chat's address and block answers.

## 4. Feature rules

### The timing rule

Every feature for week *t* uses only data from before *t*, so the model never sees the window it predicts. The one exception is calendar items known in advance: holidays, ASP days and moving days in the 28 days from *t*, and month and week of year. Refuse tonnage uses the month published about 45 days before *t* (`tonnage_publication_lag_days`).

### Neighbourhood

Blocks are placed in a fixed 150 m grid (`blocks.cell_m`). A block's **cell** is the rest of its own cell; its **neighbourhood** is the rest of the 3 × 3 cells around it.

### Features by factor

91 features. Each belongs to one factor, and each factor has one role (`model_features` in conf).

| Factor | Features | Definition | Role |
|---|---|---|---|
| Temperature | `ft_temp_1w`, `ft_temp_4w` | Mean daily high at Central Park, previous week and 4 weeks (°C) | Driver |
| Rainfall | `ft_rain_1w`, `ft_rain_4w` | Rainfall, previous week and 4 weeks (mm) | Driver |
| Wind | `ft_wind_1w`, `ft_wind_4w` | Mean daily maximum wind, previous week and 4 weeks (km/h) | Driver |
| Snowfall | `ft_snow_1w`, `ft_snow_4w` | Snowfall, previous week and 4 weeks (cm) | Driver |
| DSNY holidays | `ft_holiday_days_28d`, `_first_week` | No-collection holidays in the 28 days from *t*, and in its first week | Driver |
| ASP suspension days | `ft_asp_days_28d`, `_first_week` | Weekdays with ASP suspended that aren't DSNY holidays, same windows | Driver |
| Moving days | `ft_moving_days_28d`, `_first_week` | Days on the last 2 or first 3 days of a month, same windows | Driver |
| Construction permits | `ft_permits_block_13w`, `ft_permits_nbhd_13w` | DOB NOW permits issued on the block, and in its neighbourhood, previous 13 weeks (log1p) | Driver |
| Refuse tonnage | `ft_refuse_tons_per_unit` | District refuse tons per residential unit, latest published month | Driver |
| Small-building share | `ft_small_bldg_unit_share` | Share of the block's residential units in 1–9 unit buildings | Baseline |
| Vacant or industrial land | `ft_vacant_industrial_lot_share` | Share of the block's lots with PLUTO land use 6 (industrial) or 11 (vacant) | Baseline |
| Restaurants | `ft_restaurants_block`, `ft_restaurants_nbhd` | Restaurants on the block, and in its neighbourhood | Baseline |
| Litter baskets | `ft_litter_baskets_block` | Baskets whose nearest lot is on the block | Baseline |
| Size and land use of the block | 25 features | Lots, units, buildings, lot and floor areas (residential, commercial, retail, office), tallest building, median year built, shares of lots by building type (1–2 family, walk-up, elevator, mixed use, commercial, transport, public, open space, parking), corner lots, borough, and blocks and units in its cell | Baseline |
| Prior trends | 36 features | For the row's own type and for every other type: calls on the block in the previous 1, 4, 13 and 52 weeks and weeks since the last call (capped at 260); in its cell and neighbourhood over 4, 13 and 52 weeks; in its district over 4 weeks. Plus each type's block calls over 13 and 52 weeks (blank for the row's own type) | Prior trend |
| Call type | 6 features | One-hot call type of the row | Call type |
| Time of year | `ft_month`, `ft_week_of_year` | Month and ISO week of *t* | Season |

Missing values are left to XGBoost: tonnage before its first published month, and the blank own-type cross features.

### Model

| Setting | Value |
|---|---|
| Algorithm | XGBoost `binary:logistic`, depth 6, learning rate 0.08, 300 rounds, `max_bin` 256 |
| Data loading | An `xgb.DataIter` feeding a `QuantileDMatrix` in chunks of 100,000 rows, so training fits in 4 GB |
| Cadence | Retrained weekly (Mondays, or when no model exists); scored nightly |
| Threads | 8 locally, 2 on Fly (`conf/fly/parameters.yml`) |

### Validation

Three splits (`validation.block_splits`), each holding out a random 20% of blocks. The model trains on the other blocks over the training weeks that end 4 weeks before the test window, and is scored on the held-out blocks in 13 test weeks (every second week of the last 25 labelled weeks). The baseline ranks blocks by their calls of the same type in the previous 13 weeks (ties broken by 52 weeks).

| Call type | Average precision: model / baseline | Precision in the top 200 blocks: model / baseline | Expected / actual blocks with a call per week |
|---|---|---|---|
| Dirty condition | **0.427** / 0.386 | 0.628 / 0.586 | 628 / 641 |
| Illegal dumping | **0.255** / 0.217 | 0.370 / 0.333 | 410 / 417 |
| Missed collection | **0.236** / 0.207 | 0.345 / 0.315 | 467 / 485 |
| Residential disposal | **0.181** / 0.149 | 0.226 / 0.206 | 170 / 172 |
| Litter basket | **0.096** / 0.063 | 0.088 / 0.073 | 54 / 58 |
| Commercial waste | **0.103** / 0.074 | 0.084 / 0.072 | 47 / 52 |

The sum of chances is within 2–10% of the blocks that do get a call, so places can add up their blocks' chances as blocks expected to get a call.

### How effects are measured

SHAP values (`pred_contribs`) are summed by factor. A factor's contribution is measured in chance terms:

| Quantity | Formula | Read as |
|---|---|---|
| Contribution `c_f` | `σ(m) − σ(m − φ_f)`, with *m* the log-odds and φ_f the factor's SHAP sum | Chance points the factor adds to the block's chance |
| Relative push `r_f` | `c_f / (p − c_f)` | Percent change against the chance without the factor; used by the rules |
| A place's effect | Σ `c_f` over its blocks where the factor is surfaced | Blocks expected to get a call that the factor adds or removes |
| Typical push (driver links) | Mean \|`r_f`\| over a SHAP sample of 40,000 rows per type across training weeks | How much a factor usually moves a block's chance |

### Driver links

`final_driver_links` gives each shown factor's link to each KPI:

| Field | Meaning |
|---|---|
| Typical push | Mean of \|c / (p − c)\| over the SHAP sample: how much the factor usually moves a block's chance, as a percent of the chance without it |
| Direction | `+` if higher values raise the chance, `-` if they lower it, otherwise mixed (drivers only) |

![Typical push on a block's chance by factor and call type](images/drivers_by_call_type.png)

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

Each feature's SHAP values over 5,000 rows from the last year of training weeks. Colour shows the feature's value; position shows the push on the log-odds of a call.

| | |
|---|---|
| ![Dirty condition](images/shap_dirty_condition.png) | ![Illegal dumping](images/shap_illegal_dumping.png) |
| ![Missed collection](images/shap_missed_collection.png) | ![Residential disposal](images/shap_residential_disposal.png) |
| ![Litter basket](images/shap_litter_basket.png) | ![Commercial waste](images/shap_commercial_waste.png) |

### Roles: how a factor may be described

| Role | Factors | How the chat may describe it |
|---|---|---|
| Driver | Weather, holidays, ASP days, moving days, permits, tonnage | A condition in the period that raised or lowered the chance, with its chance points (a block) or expected blocks (a place) |
| Baseline | Building mix, restaurants, vacant land, baskets, size and land use | A typical condition of the block: why its chance is higher or lower ("due to"), with its value against the median block in its district. Never a change, never "adds" |
| Prior trend | The block's and its neighbours' recent calls | Never shown: a KPI's history doesn't explain it |
| Call type | The row's type | Never shown |
| Season | Month and week of year | "The time of year" |

Static drivers are baselines by rule: `time_grain: static` in `metrics.drivers` makes them so.

### Surfacing rules: which effects the chat may cite

`apply_driver_rules` marks each block × period × type × factor contribution surfaced (`s_<factor>`) only if it passes both:

1. **Contributing:** its relative push is at least 1% (`min_effect_pct`). The median relative push of all driver and baseline contributions is about 1%.
2. **Logical:** it passes its factor's rule.

| Factor | Rule | Threshold or direction | Evidence ([notebooks/block_rules.ipynb](../notebooks/block_rules.ipynb)) |
|---|---|---|---|
| Temperature | Unusual on `ft_temp_1w` | ≤ 7.34 or ≥ 26.49 °C | The coldest fifth of weeks lowers every type's chance 3–8%, the hottest raises it 2–5%; the middle fifth moves it under 1% |
| Rainfall | Unusual on `ft_rain_4w` | ≤ 55.9 or ≥ 135.0 mm | The 4-week total explains more than last week's. In the current SHAP sample the larger effects sit in the middle (60–83 mm lowers chances 1.4–1.8%, 83–110 mm raises them 1.3–1.8%), not the tails (dry −0.7 to −1.9%, wet −1.0 to +0.8%), so this rule is under review |
| Wind | Unusual on `ft_wind_1w` | ≤ 15.57 or ≥ 21.23 km/h | Mixed by type: the windiest fifth raises commercial waste 2.5% and lowers the others up to 1.5%; the largest effects sit in the 2nd and 4th fifths, so this rule is under review |
| Snowfall | Present on `ft_snow_1w` | Up only up to 10 cm, down above | 1–10 cm raises chances 0.3–1.0% (delayed pickups); 10–30 cm lowers them 1.5–3.0% (suspended collection and reporting) |
| DSNY holidays | Present on `ft_holiday_days_28d` | Down only | A holiday lowers chances 0.1–0.6% (missed collection most); without one the push is the absence |
| ASP suspension days | Present on `ft_asp_days_28d` | Up only | Logical: without sweeping, litter stays. The model mostly pushes slightly down when present, so it rarely surfaces |
| Moving days | Present on `ft_moving_days_first_week` | Up only | The 28-day count barely varies, so the first week decides; moving days there raise chances 0.1–0.3% |
| Construction permits | Present on `ft_permits_block_13w` | Up only | 1–3 permits raise chances 0.3–0.5% (commercial waste 0.5–2.7%); none is the absence of construction |
| Refuse tonnage | Unusual on `ft_refuse_tons_per_unit` | ≤ 0.056 or ≥ 0.089; up only from 0.0725 | Logical only when high tonnage raises chances. The model does the opposite (the lowest fifth raises chances 2.5–4.1%, the top two fifths lower them 1.7–3.0%), so it rarely surfaces |
| Small-building share, vacant or industrial land, restaurants, litter baskets | Matches the block's level | A push up only if the block has more than the median block in its district; down only if less | Only 1–7% of pushes of 1% or more point against the block's level |
| Size and land use of the block | Contributing only | | Its features have no single direction |

Season is always kept, and prior trends and the call type are never surfaced. In the SHAP sample the rules keep: temperature 37% of block-weeks, wind 31%, rainfall 26%, construction permits 9%, snowfall 7%, DSNY holidays 4%, moving days and ASP days 1%; vacant or industrial land 41%, restaurants 22%, small-building share 16%, litter baskets 15%.

**How the chat applies them:**
- A block shows its surfaced contributions as `raising` and `lowering` lists, in chance points; typical conditions come with the median block in its district and no size.
- A district, borough or the city sums the surfaced contributions over its blocks as expected blocks (`final_place_explain`), and names a factor only if it adds or removes at least 0.5 expected blocks (`min_expected_blocks`).
- A change between two periods credits a factor only if it is surfaced in either period. A factor with a direction must be surfaced now and the change must go its way, so the rebound after a holiday is never credited to the holiday. Typical conditions never explain a change.
- Because typical conditions are compared within the district, they largely cancel when a whole district is added up. A district's "why it is high" therefore names few typical conditions; block answers name them in full.