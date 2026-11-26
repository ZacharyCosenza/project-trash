# Data science reference: data, targets and features

The rules behind the block model's data, target and features, and the business rules that decide which effects the chat may cite. Rules live in [conf/base/parameters_insights.yml](../conf/base/parameters_insights.yml); the code that applies them is in `src/insights/pipelines/`. Counts below are from the local build, with data through 2026-11-15.

| Section | Covers |
|---|---|
| [1. Data](#1-data) | Sources, how current each one is, schemas, the date windows, and how records are placed on blocks and districts |
| [2. Target variable rules](#2-target-variable-rules) | What the target is, how it is built, and its known quirks |
| [3. Feature rules](#3-feature-rules) | How every feature is built and timed, how effects are measured, and which effects may be surfaced |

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
| Calendar rules | `parameters_insights.yml` (calendar) | DSNY holidays, ASP suspension days, moving days | Lunar and religious ASP dates are added by hand each year | |

PLUTO, restaurants and baskets are snapshots: the current state is applied to every week, so block traits don't change over time in the model.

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
| `t_*` | The 25 block traits behind the size and land use features (§3) |

**Model inputs** (`int_block_inputs`, a pickle): there is no row-per-feature table. Calls and permits are stored as sorted `entity × weeks + week` keys, so any count over any window is two `searchsorted` lookups. `materialize(inputs, feature_map, block, week, kpi)` builds the float32 feature matrix for any list of rows, and refuses a column order that disagrees with the feature map.

**Block scores** (`model_block_scores`, published as `final_block_scores`): 517,266 rows, one per block, call type and scored period.

| Column | Meaning |
|---|---|
| `period`, `period_start`, `period_end`, `kpi`, `block_idx` | Where and when |
| `margin`, `chance` | Log-odds and the chance of at least one call in the 28 days |
| `had_call`, `calls` | For past periods, whether a call with a tax lot came, and how many |
| `c_<factor>`, `s_<factor>` | Each shown factor's contribution in chance terms (§3) and whether the rules surface it |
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

## 2. Target variable rules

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
| Missed collection | Can only be filed from 8 am the day after collection, and not for days DSNY suspends collection, so it collapses after holidays and snow. Volume fell by 40% in 2024 | Holiday and snow features with direction rules (§3); prior-trend features follow the level |
| Residential disposal | 311 added the descriptors "Waste Not Separated" and "Bin Not Used" on 2025-04-01 | Recorded as a data break that the chat mentions |
| Litter basket | 36% of calls have no `bbl` (baskets sit on corners and sidewalks) | Fewer labels; the nearest lot carries them in the chat |
| Litter basket, commercial waste | Base rates of about 1% | Their average precision is low in absolute terms; compare with the baseline |

### Repeat flag

A request is a **repeat** if the same site had a request of the same call type in the 28 days before. It feeds the chat's address and block answers.

## 3. Feature rules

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

### Adding or changing a feature

1. **Build it:** write a function in `src/insights/pipelines/intermediate/features.py` that returns its columns for any (block, week, type) rows, and add it to `FEATURE_BLOCKS`.
2. **Map it** in `parameters_insights.yml`:
   - add the driver to `metrics.drivers` (with `name`, `explains`, grain and source);
   - list its features under `model_features.drivers` or a group;
   - define each feature under `feature_definitions`.
3. **Respect the timing rule:** use only data from before *t*, unless the value is known in advance.
4. **Check it:** `materialize` refuses columns that don't match the feature map, so a mapping mistake fails the run.
5. **Add a surfacing rule if it needs one,** with its evidence in `notebooks/block_rules.ipynb`.
6. **Retrain and update the docs:** `kedro run --pipelines train` and `--pipelines validate`, then update this file, the README and the portfolio page (see CLAUDE.md).
