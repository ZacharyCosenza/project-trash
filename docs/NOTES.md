# project-trash notes

Research behind the trash KG (design in README.md). Checked 2026-11-20. All data analysis uses 2025-01-01 to 2026-11-15.

**Status (2026-11-22).** Built and running; the README describes the current system. Sections 1, 2 and 7 below are the original research and build plan, and their file paths and names are historical.

Architecture:
- **Nightly refresh** (`src/insights`, kedro): raw → intermediate → model → final.
- **Chat service** (`src/chat`): reads only the final layer.
- **Configuration:** all in `conf/base`.

The hand-written hypotheses (IDs such as DC14 or ID2 in §4 and §5) were removed. Drivers and their links to KPIs come from the weekly district model's SHAP values. Collection schedules and the schedule tool were removed, because they are neither KPIs nor model drivers.

**Driver test (2026-11-22).** Each candidate driver not yet in the model was added to the 39-feature model on its own, and removed from the full set, across the temporal, district and random schemes with 2 seeds, plus permutation importance. A driver was kept if it didn't worsen temporal or district nMAE by more than 1 standard error and had permutation signal. Kept: refuse_tons, repeat_location_share, construction_permits (47 features; temporal nMAE 0.4980 against 0.4989). Dropped: reporting_propensity, disorder, commercial_lot_share, pickups_per_week, permitted_events, neighbour_dumping, dsny_summonses, holiday_season.

## 1. project-kg: what it is and what carries over

`/home/zaccosenza/code/project-kg` is a Claude agent that answers analytics questions by calling tools over three graphs instead of writing SQL.
- Entity graph (`kg/graph.py` from `config/entity_graph.json`): table rows become nodes and column pairs become edges. Edges marked `hierarchy: true` define roll-up, and the levels are derived from them.
- Causal graph (`config/causal_graph.json`): metric nodes (kpi or driver, polarity, description, synonyms, guidance, caveats). Edge types are `INFLUENCES` (direction, lag, strength, rationale, evidence hypothesized or estimated), `COMPOSED_OF` (ratios) and `MEASURED_BY`.
- Bridge (`config/bridge.json`): per metric, the level and time grain it is measured at, how it rolls up across entities and across time (sum, mean, max, ratio), and where its plan sits.
- Calendar graph from `data/calendar.csv`: week to month to quarter to year.
- Roll-up rules:
  - Values only roll up; they are never allocated down.
  - A metric is reportable at a level only if every entity sits in exactly one parent there (`reportable_levels`), so overlapping geographies are refused.
- Load-time checks refuse an inconsistent config or data.
- Status thresholds and standing alerts live in `config/rules.json`. The baselines are trailing_12m, prior_period, year_ago and plan.
- `kg/analysis.py` does the calculations:
  - `change`: the gap to a baseline and whether that gap is getting worse.
  - `peer_compare` and `rank_all`.
  - `diagnose`: each driver's deviation from its peer median, times the path's sign and its strength weight.
  - Alert checks.
- `kg/tools.py` holds 15 tools whose docstrings are the tool definitions. Skills (`skills/*.md`) are short workflow procedures loaded with `load_skill`.
- `kg/agent.py` runs the Anthropic `tool_runner` loop with a 3-sentence answer limit and a rewrite pass. `kg/grader.py` is an LLM judge. `run.py` runs the eval sets in `eval/experiments.yaml` and writes logs with provenance hashes.
- Settings: agent `claude-sonnet-5-5`, grader `claude-opus-5-5`, key `ANTHROPIC_KEY` from the environment or the keys file named in `config/settings.json`.
- Data is in long format, `entity_type, entity_id, metric_id, period, value`, across `observations*.csv` and `plans.csv`.

Carries over: graph building and load checks, roll-up rules, calendar, status and alerts, diagnose, skills, the agent loop, the grader, run.py and provenance.

Changes for trash:
- Personas and decisions (`decisions.json`, the scope checks in `load_skill`) are dropped. Skills stay as workflows.
- Six KPIs, one per kind of trash call (README §5). Every other metric is either a driver with hypothesis edges to one or more KPIs, or a component of a driver ratio.
- Time is recorded by day, and the calendar runs day to month, quarter and year with no week grain. Comparisons use rolling day windows instead of complete periods, so `change` and the alert checks need that code change. `lag_months` becomes `lag_days`.
- No plan or forecast baseline for now. project-311's weekly forecast and its `week_start` stay on the ML side.
- Pharma tools (vacancies, MMx, risk) go. New tools cover addresses, schedules, raw requests and hypothesis tests (README §7).
- Edge evidence gains a third state, tested in data (supported, not supported or mixed), next to hypothesized.
- The place hierarchy has no overlapping geographies, and every node type links to the KPI.

## 2. 311 trash call structure

Source: 311 Service Requests from 2020 to Present, `erm2-nwe9`.
- Useful fields: `created_date`, `agency`, `complaint_type`, `descriptor`, `community_board`, `bbl`, `incident_address`, `latitude`, `longitude`, `open_data_channel_type`, `status`, `resolution_description`.
- No app token is needed at these volumes.

DSNY complaint types, Nov 2025 to Nov 2026 (live count):

| complaint_type | calls | KPI |
|---|---|---|
| Dirty Condition | 73,000 | dirty_condition |
| Illegal Dumping | 40,053 | illegal_dumping |
| Missed Collection | 36,774 | missed_collection |
| Residential Disposal Complaint | 14,249 | residential_disposal |
| Litter Basket Request / Litter Basket Complaint | 4,282 / 1,636 | litter_basket |
| Dumpster Complaint / Commercial Disposal Complaint | 2,281 / 1,588 | commercial_waste |
| Street Sweeping Complaint, Lot Condition | 9,191 / 1,735 | none (candidates to add later) |
| Snow or Ice | 63,942 | none (not trash) |
| Derelict Vehicles, Vendor Enforcement, Obstruction, Graffiti, Dead Animal, Illegal Posting | 37.5k, 25k, 23k, 17k, 11.7k, 5.9k | none |
| Rodent (DOHMH) | 27,460 | none |

There are six KPIs, one per row with a KPI name. Their descriptors and 2025 volumes are in README §5. Every other 311 call counts only toward the reporting-propensity driver.

How project-311 does it (`/home/zaccosenza/code/project-311`):
- Pulling:
  - Weekly counts are aggregated by Socrata in one SoQL query per complaint group (`src/modeling/pipelines/raw/nodes.py`: `fetch_calls_weekly`, `fetch_calls_weekly_by_group`), grouped by `community_board` and ISO week and keyed to the week's Monday.
  - The pipeline doesn't page (`$limit=50000`). A paged, cached version is in `notebooks/nyc_api.py` (`_paginated_get`).
- Trash definition: the group `sanitation_trash` is Dirty Condition, Missed Collection, Illegal Dumping and Request Large Bulky Item Collection (`conf/base/parameters.yml`).
- District keys:
  - Districts are keyed by the raw `community_board` string, e.g. "12 MANHATTAN".
  - A deny-list drops "0 Unspecified", "QENB" and "Unspecified <BORO>".
  - 71 keys remain: 59 CDs plus 12 joint interest areas (parks and airports: 164, 226-228, 355-356, 480-484, 595). Boundaries come from `5crt-au7u`.
- Model:
  - One XGBoost model per group, on log1p weekly counts, with 23 features: own lags, year-ago lags, week of year, events, Central Park weather and the district as a category.
  - Sanitation test results: MAE 6.72 against a last-week baseline of 8.92, P@5 0.836 against 0.792.
  - Sanitation calls per district-week: mean 35, median 30, max 343.

Quirks:
- **The bulky item type ended.** Request Large Bulky Item Collection stops on 2022-09-29 (632k rows before, none after). project-311's `sanitation_trash` target therefore steps down inside its training window, which starts 2022-02. Leave this type out here.
- **Analysis window: 2025-01-01 to today.** All evidence uses only this window. Two older breaks don't affect it: Missed Collection halving in Jan 2024 (every descriptor at once, probably an intake change) and the bulky item type ending in 2022.
- **311 categories changed in Apr 2025.** Residential Disposal gained "Waste Not Separated" and "Bin Not Used", and "Trash Not Separated from Recycling" ended. That month's spike is partly the new categories and partly the composting mandate.
- **The test split leaks.** project-311 splits rows at random, stratified by week, so the same weeks appear in train and test. Its time-based check (`notebooks/04_wow_pred.ipynb`) scores clearly worse. Use time-based splits here.
- **Missed Collection has filing rules.** It cannot be filed for days when DSNY suspends collection (holidays, snow operations), and only from 8am the day after collection day. Expect a dip during a suspension and a rebound after it.
- **Some requests have no coordinates.** These, and street or intersection locations without a lot, still carry `community_board`. They go to a placeholder "unplaced" sub-section in their district, so that district totals stay complete.
- **`week_start` is an ML convention.** project-311 keys weeks to their Monday. That stays in the ML model; the KG works from calendar dates.
- **Reporting bias.** Call counts mix real conditions with how readily people complain, and that varies by neighbourhood (Kontokosta and Hong 2017; Annals of Applied Statistics 2025). The DSNY Scorecard is the only objective cleanliness measure, and it stopped in Oct 2023. It is used offline to check the reporting-propensity hypotheses (DC1, ID4), not as a graph node. Diagnoses are worded "consistent with".
- **Descriptors are unused.** project-311 never uses `descriptor`, but it splits the complaint types further (for example Dirty Condition into trash, litter and sweeping). Profile the descriptors in the data step before fixing the KPI's type list.

## 3. Data sources

IDs, columns and last update dates come from the Socrata metadata API on 2026-11-20. Rows marked "verify" were not checked against the API.

Only sources that feed the KPI, a driver or the place hierarchy are in the graph.

| Dataset | ID | Geography | Time | Feeds |
|---|---|---|---|---|
| 311 Service Requests | erm2-nwe9 | address, lat/lon, community_board | timestamp | the six KPIs; reporting_propensity, repeat_location_share, neighbour_dumping |
| DSNY Sections / Districts / Zones | 7vgu-qbur / i6mn-amj2 / ak2e-nbe8 | polygons | static | place hierarchy; district adjacency |
| DSNY Frequencies | rv63-53db | sub-section polygons | snapshot 2026-09 | sub-section level; pickups_per_week |
| DSNY Monthly Tonnage | ebb7-mvp5 | communitydistrict | month | refuse_tons |
| DSNY Litter Basket Inventory | 8znf-7b2c | point | snapshot 2026-11 | litter_baskets (DSNY baskets only, not Parks) |
| PLUTO | 64uk-42ks | lot | yearly | lot level; small_bldg_unit_share, vacant_industrial_lot_share, residential units for reporting_propensity |
| Restaurant Inspection Results | 43nn-pn8j | address, lot | day | restaurants (unique camis) |
| DOB NOW: Build – Approved Permits | rbx6-tga4 | lot, lat/lon | issued date | construction_permits (Active Projects 8586-3zfm turned out to be school construction only) |
| NYC Permitted Event Information | tvpp-9vvx (historical bkfu-528j) | community_board | event dates | permitted_events |
| OATH Hearings Division Case Status | jz4z-kudi | borough, block, lot | day | dsny_summonses (filter `issuing_agency`) |
| 311 Graffiti and Derelict Vehicles | erm2-nwe9 | community_board | day | disorder |
| Open-Meteo archive | not Socrata | Central Park point | day | temp_max, rain_mm, snowfall_cm, wind_max |
| DSNY no-collection holidays | nyc.gov/dsny news | citywide | day | collection_suspended (hand-built: New Year, Memorial Day, July 4, Labor Day, Thanksgiving, Christmas) |
| ASP suspension calendars | DOT: asp-calendar-2025.pdf and the 2026 list on nyc.gov/dot | citywide | day | asp_suspended |
| Residential containerization | DSNY: lidded bins for 1–9 unit buildings from Nov 12, 2024; MN9 Empire Bin pilot June 1, 2025 to May 31, 2026; official NYC Bins required June 1, 2026, enforced Sept 8, 2026; BK2 Empire Bins fall 2026 | district | dates | containerized (hand-built) |
| Curbside composting | DSNY: citywide by Oct 7, 2024; mandatory with fines from Apr 1, 2025 | citywide | dates | compost_service (hand-built) |

Left out of the graph because they wouldn't connect to the KPI through a driver:
- DSNY Garages (xw3j-2yxf)
- Commercial Waste Zones (8ev8-jjxq)
- Council districts, police precincts, ZIP codes and rat mitigation zones. These overlap districts, so the KPI can't roll up into them.
- SweepNYC / PlowNYC (c23c-uwsm / rmhc-afj9). They hold the last visit only, with no history.
- Census and ACS. PLUTO residential units replace population, so nothing needs the tract-to-CDTA crosswalk.
- Rodent Inspection (p937-wjvj). Rats are an outcome, not a driver of trash calls.
- Scorecard ratings (rqhp-hivt). Used offline to check DC1 and ID4 only.
- Rule changes before 2025: the set-out time rule (Apr 1, 2023) and the commercial bin rule (all businesses from March 2024, per DSNY's MN9 report). Neither changes inside the analysis window, so neither can be tested.

Databook.nyc (WeGov, nonprofit) is built from about 60 open datasets, focused on budgets, capital projects, contracts and community-board budget requests (`vn4m-mk4t`). It has district pages for CDs and sanitation districts and an MCP server at `https://api.databook.nyc/mcp` (no auth for reads, 60 requests per minute). It lists no DSNY or 311 tables. It could later add sanitation budget requests and capital projects per district; it isn't needed for the local v1.

## 4. KPI–driver checks, 2025-01-01 to 2026-11-15

These are association checks, not causal tests. The scripts are in the scratchpad, not in the project.

**Coverage:** 320,071 trash calls. 99.3% are placed in one of 59 districts and 99.2% in one of 610 DSNY collection sub-sections, by lat/lon. All 610 sub-sections have at least 300 residential units, so all are kept. Individual addresses are too sparse for weekly counts; they are used only for the repeat-location check.

**Grain:** weeks run Monday to Sunday, from 2025-01-06 to 2026-11-15, and months run Jan 2025 to Oct 2026. Day-level checks use the full window.

### Method

1. **Static drivers** (building mix, restaurants, land use, baskets, pickups):
   - For every week or month, a Spearman ρ across places between the KPI rate per 1,000 residential units and the driver.
   - The tables report the median over periods, a version with both variables residualised on density rank, and the share of periods with the expected sign.
2. **District drivers that change over time** (events, permits, non-trash calls, disorder, tonnage, summonses, neighbours' dumping):
   - Remove place and period effects from log counts (two-way fixed effects).
   - Correlate the KPI with the driver shifted by -4..+4 weeks or -2..+2 months, and by -7..+7 days at district-day level.
3. **Citywide drivers** (weather, holidays, ASP days, moving days, holiday season):
   - Correlate short-run swings in each place's KPI with swings in the driver. A swing is the value minus its centred 9-week or 5-month moving average.
   - Lags as above.
   - Day-level check: event studies on citywide daily ratios to a normal day for that month and weekday (holidays excluded from "normal").
4. **Lead or lag:**
   - A driver is *leading* when the expected-sign correlation is strongest at lags ≥ 0 (the driver moves first) and *lagging* when it is strongest at negative lags.
   - Where the peak is the same day and symmetric, it is *coincident*.
   - Lead/lag classes come from the daily and weekly results, because the 5-month swings are too short for timing.
5. **Policy steps:**
   - Compost and "Bin Not Used" by month.
   - NYC Bins as a dose-response: district-month log counts on small-building share × after June 2026 and × after Sept 2026, with district and month effects.
   - The MN9 Empire Bin pilot as a difference-in-differences: Jan–May 2026 against Jan–May 2025 (same months, so no seasonal bias), MN9 against the other 11 Manhattan districts.
6. **Repeat locations:** a call is a repeat when the same address (or rounded lat/lon) had a call of the same KPI in the previous 28 days. Spike periods are the top 5% of place-period residuals with at least 3 calls.

### Main results

**Cross-section, median ρ (district wk / mo · sub-section wk / mo; density-controlled monthly district ρ in brackets):**

| Driver | DC | ID | MC | RD | LB | CW |
|---|---|---|---|---|---|---|
| small_bldg_unit_share | 0.24 / 0.31 · 0.02 / 0.15 | 0.54 / 0.64 · 0.13 / 0.33 (0.47) | 0.73 / 0.80 · 0.32 / 0.57 (0.58) | 0.32 / 0.44 · -0.06 / 0.09 | | |
| disorder (district) | 0.28 / 0.34 | 0.62 / 0.72 (0.65) | | | | |
| refuse_tons per unit (district) | 0.30 / 0.35 | 0.40 / 0.48 (0.34) | 0.39 / 0.42 (0.20) | | | |
| reporting_propensity (district) | 0.36 / 0.43 | 0.29 / 0.31 | | | | |
| vacant_industrial_lot_share | 0.22 / 0.27 · 0.13 / 0.17 | 0.16 / 0.18 · 0.13 / 0.18 (0.08) | | | | |
| restaurants per 1k units | | | | 0.12 / 0.20 · 0.08 / 0.12 | 0.17 / 0.26 · 0.12 / 0.20 | 0.23 / 0.34 · 0.12 / 0.19 |
| commercial_lot_share | | | | | 0.13 / 0.15 · 0.17 / 0.23 | |
| litter_baskets per km² | -0.08 / -0.12 · 0.08 / 0.03 (0.07) | | | | 0.14 / 0.14 · 0.17 / 0.24 | |
| pickups_per_week | -0.01 / -0.02 · 0.07 / 0.01 | | -0.61 / -0.66 · -0.24 / -0.44 (-0.19) | -0.05 / -0.09 · 0.13 / 0.06 | | |

Weekly ρ is lower than monthly because weekly counts per place are small and noisy. The same applies to sub-sections against districts.

**Day-level event studies (ratio to a normal day):**

| | DC | ID | MC | RD | LB | CW |
|---|---|---|---|---|---|---|
| DSNY holiday, day 0 | 0.73 | 0.61 | 0.04 | 0.72 | 0.54 | 0.65 |
| days 1–5 after | 1.09–1.18 | 1.06–1.20 | 0.00, 0.06, 0.17, 0.61, 0.99 | 1.01–1.11 | 0.87–1.14 | 0.96–1.26 |
| ASP-only weekday, days 1–3 after | 1.09–1.10 | 1.03–1.05 | 0.75–0.92 | 1.02–1.07 | 1.10–1.11 | 0.99–1.07 |
| Snow ≥2 cm, days 0–1 / 2–6 / 7–13 / 14–20 / 21–27 | 0.65 / 0.79 / 0.96 / 1.07 / 1.06 | 0.64 / 0.83 / 0.93 / 1.07 / 1.03 | 0.68 / 0.33 / 0.59 / 1.29 / 1.11 | 0.70 / 1.03 / 0.94 / 1.01 / 1.02 | 0.78 / 0.74 / 0.89 / 1.06 / 1.13 | 0.75 / 0.89 / 0.93 / 1.01 / 1.04 |
| Last 2 days of month / days 1–4 | 1.02–1.03 / 0.99–1.06 | 1.07–1.08 / 1.01–1.10 | 0.96–1.00 / 0.75–0.99 | 1.04–1.06 / 0.98–1.11 | 0.96–1.05 / 1.00–1.10 | 1.01–1.09 / 0.91–1.14 |
| Temperature swing, daily r at lag -1 / 0 / +1 | 0.22 / 0.36 / 0.23 | 0.18 / 0.29 / 0.19 | -0.01 / 0.03 / 0.04 | 0.10 / 0.12 / 0.08 | 0.15 / 0.18 / 0.06 | 0.05 / 0.11 / 0.13 |
| Rain, daily r at lag 0 / +1 | -0.29 / -0.13 | -0.27 / -0.14 | 0.06 / 0.01 | -0.17 / -0.02 | -0.16 / -0.13 | -0.11 / -0.08 |
| Wind, daily r at lag 0 | -0.14 | -0.18 | 0.01 | 0.00 | -0.10 | -0.05 |
| December 2025 per day vs Nov 2025 and Jan 2026 | 0.92 | 0.95 | 1.55 | 0.77 | 0.88 | 0.98 |

The window had 10 DSNY holidays, 56 ASP-only weekdays and 8 snow events: 2025-01-19, 02-06, 02-12, 12-14, 12-26; 2026-01-17, 01-25, 02-22. Winter 2025–26 brought more than 43 inches of snow, per DSNY.

**Within-place changes:**
- **Little local co-movement:** at district-day level with place and day effects removed, events, DOB permits, disorder calls and non-trash calls show almost none with any KPI. The largest are DC with non-trash calls (r 0.04, same day) and DC and ID with disorder (r 0.03, same day). These drivers act as levels, not as triggers.
- **Summonses follow complaints:** month r 0.05 for ID, best at -1 month, with no fall 1–2 months after summonses.
- **Neighbour dumping is regional co-movement, not displacement:** weekly r 0.04–0.06 at -2..+2 weeks in both directions, and 0 in the same week.
- **Refuse tonnage, same month:** r 0.18 (DC), 0.11 (MC), 0.06 (ID).

**Policy steps:**
- **Compost mandate (Apr 1, 2025):**
  - Compost misses went from 608 (Mar) to 1,994 (Apr) and 1,649 (May), then about 500–850 a month from Oct 2025.
  - "Waste Not Separated" went from 4 to 1,312, then about 100–330 a month.
- **NYC Bins (required June 1, enforced Sept 8, 2026):**
  - "Bin Not Used" rose from 164 (Aug 2026) to 294 (Sept) and 254 (Oct).
  - Dose-response per +10 points of small-building share: RD +2.2% from June and a further +2.2% from Sept; other KPIs within ±2%, LB -5% and CW -6% (small counts).
- **MN9 Empire Bins (from June 1, 2025),** Jan–May 2026 against Jan–May 2025, MN9 against the other 11 Manhattan districts:

  | | DC | ID | MC | RD | LB | CW |
  |---|---|---|---|---|---|---|
  | MN9 change | -2% | 0% | -60% | -32% | +20% | -24% |
  | other Manhattan median | +17% | +4% | -40% | -32% | -15% | -18% |
  | difference | -12% | -7% | -31% | +8% | +46% | +2% |
  | MN9 rank among 12, 1 = biggest fall | 4 | 5 | 1 | 6 | 10 | 6 |

  DSNY's own year-over-year figures (June 2025–May 2026 against the prior year, no comparison area) are -18% dirty conditions, -12% illegal dumping and -23% rat sightings.

**Repeat locations:**
- Share of calls from repeat locations, spike periods against other periods:
  - DC: 0.37–0.40 against 0.26 by district, 0.36–0.39 against 0.22–0.29 by sub-section.
  - ID: 0.26–0.28 against 0.18–0.19 by district, 0.29–0.34 against 0.18–0.24 by sub-section.
- About 10 points of a typical spike comes from locations that already called in the previous four weeks.

**What changed from the 2023–2025 first look:**
- Restaurants matter less once measured per period (CW ρ 0.34 monthly against 0.53 annually).
- Disorder is the second-strongest level driver of dumping.
- ASP suspension days are now seen for DC and LB (+9–11% on days 1–3).
- The holiday rebound in Missed Collection is small (+9–13% on days 6–7).
- Wind reduces reports, the opposite of the hypothesis.
- Events and construction permits show nothing.
- Summonses follow complaints and show no deterrence.

## 5. Research on the causes of urban waste

Studies used to generate or check hypotheses, with the README §6 IDs each one informs.

| Source | Setting | Finding | Hypotheses |
|---|---|---|---|
| Keizer, Lindenberg and Steg (2008), "The Spreading of Disorder", *Science* 322 | Groningen field experiments | People litter more where there is already litter or graffiti; disorder spreads across norms | DC4, ID2 (disorder) |
| Schultz et al. (2013), "Littering in Context", *Environment and Behavior* | 9,757 people at 130 US public sites | Littering depends on existing litter and on receptacle presence and placement; 65% of smokers littered butts | LB1, DC14, DC4 |
| Hohl et al. (2023), *Journal of Environmental Management* | Flint, Michigan | Dumping determinants: economic decline, vacancy, lack of monitoring, poor visibility, physical disorder, seclusion. Complaint data miss actual hotspots | ID1, ID2, ID5; reporting bias |
| UK FixMyStreet analysis (2025, *Cities*) | 45,569 dumping reports, geographically weighted regression | Dumping happens on narrow, quiet, low-income residential streets, often under a tree | ID1, ID5 |
| EPA Region 5 Illegal Dumping Prevention Guide (2026) | US guidance | Dumping peaks at night; tenant move-in and move-out and evictions raise it; bulky items dominate; more is noticed after snow melt and in outdoor seasons | ID6, ID7, DC10 |
| Seattle, via EPA PAYT pages | US city | 60–80% of dumping incidents involve remodelling waste, old appliances and construction debris | ID13 (not seen with DOB permits) |
| PAYT studies (Duke 1997; SERA; Korea 2008) | US, Korea | Disposal cost mostly doesn't raise dumping in US towns. In Korea a 1% bag price rise came with 3% more dumping reports | Disposal friction; no driver in window (NYC bulk pickup moved to appointments in 2022) |
| St. Louis illegal dumping indicator | US city | Reporting rates differ about 4× by neighbourhood race | DC1, ID4 (reporting propensity) |
| Kontokosta and Hong (2017); Annals of Applied Statistics (2025) | NYC 311 | Propensity to complain varies by neighbourhood; complaints mix conditions and reporting | DC1, ID4 |
| Amsterdam clean inner city studies (2023–2025) | Amsterdam | Litter and overflowing-bin complaints +61% in 2023, from deposit-return scavenging and tourist density; removing some bins helped locally | LB1, DC14; tourism (no NYC data) |
| Paris bin visibility experiment (2023) | Paris | More visible bin bags change disposal behaviour | LB1 |
| Lev, Negev and Ayalon (2026), *Waste Management and Research* | Natural open spaces | Littering is linked to bins, maintenance, existing litter and wind | DC16, LB8 (wind, not seen in NYC reports) |
| Australian litter study (2022), *Environmental Research Letters* | Australian cities | Debris load is predicted by population density and economic disadvantage | ID1, DC2 |
| DSNY MN9 pilot results (Aug 21, 2026) | Manhattan CD9 | Year over year: -23% rat sightings, -18% dirty conditions, -12% illegal dumping; Empire Bins kept trash out of snowbanks | DC12, ID12, MC7 |
| DSNY rules and releases | NYC | Set-out times Apr 2023; all businesses containerize March 2024; 1–9 units bins Nov 2024; compost mandatory Apr 2025; NYC Bins June and Sept 2026; 21% more dumping summonses and 337 cameras in FY2025 | MC4, RD1, RD2, ID14 |

Taken together:
- **The literature agrees on visible disorder, vacancy and low monitoring as the drivers of dumping.** In NYC, disorder calls, small-building share and vacant or industrial land carry the strongest dumping links.
- **Littering responds to receptacles and to existing litter.** Baskets raise basket complaints but show no effect on dirty conditions across places, consistent with baskets being placed where litter already is.
- **Complaint data measure reporting as well as conditions.** Hence the propensity and repeat-location drivers, and the "consistent with" wording.

## 6. ML features for district-week prediction

This section is for the ML model only. Weeks and `week_start` are its convention, not the KG's. Targets: one head per KPI (dirty, dumping, missed, disposal, basket, commercial), since each responds to different mechanisms (README §6). Every feature has to be known on Monday for the coming week.

Priority 1:
1. Own lags 1-6 weeks and year-ago lags per type; 4- and 13-week means; the 4-vs-13 trend.
2. Collection suspensions: a holiday or snow suspension this week or last week, and which collection day it falls on.
3. Collection days in the week, weighted by each sub-section's schedule code.
4. Snowfall and snow days (last week and forecast), rain, temperature max.
5. Moving churn: month-end and month-start days in the week, the May to September season, the Sept 1 lease turnover.
6. Permitted events per district-week.
7. Alternate side parking suspension days (fewer sweeps).

Priority 2 (slow-moving context):
8. Refuse tons per residential unit (last published month).
9. Pickups per week; litter baskets per km of street.
10. Share of units in 1-9 unit buildings; restaurant count; vacant and industrial lot share.
11. Reporting propensity: non-trash 311 calls per residential unit over 13 weeks; share filed by app or online.
12. Containerization status and weeks since it started.

Priority 3 (check for leakage and reverse causation):
13. DSNY summonses in the last 4 weeks.
14. Neighbouring districts' dumping lags (spillover).
15. Repeat-location share over the last 4 weeks.

Evaluation: time-based split only; the same ranking metrics as project-311 (P@5, NDCG@5, MRR) against the last-week baseline; Request Large Bulky Item Collection dropped.

## 7. Build plan (each step stops for review; nothing runs the Claude API without an explicit go)

Status (2026-11-21, historical): steps 1-4 and 6 were built as scripts; since replaced by the kedro refresh (see the status at the top). Step 5 runs live in `test_hypothesis` rather than as a stored panel-regression file. The one-off policy drivers (composting mandate, NYC Bins, MN9 Empire Bins) and their hypotheses (DC12, ID12, MC4, MC7, RD1, RD2) were removed from the code; their before-and-after numbers in §4 stay as background.

1. **Docs.** Create the folder, NOTES.md and README.md. (this step)
2. **Data pull.**
   - Write `data/pull.py`: paged Socrata pulls with a local cache, using the pattern of `_paginated_get` from project-311 `notebooks/nyc_api.py`, copied rather than imported. Open-Meteo weather uses the pattern of `fetch_weather_weekly` from project-311 `raw/nodes.py`.
   - Raw 311 trash rows since 2021-01-01 go to `data/0_raw/` as parquet (about 1M rows), along with the other sources in §3.
   - Profile the descriptors and check district keys and date coverage.
3. **Geography and tables.**
   - Write `data/build_tables.py`: point-in-polygon placement of locations and lots into sub-sections (geopandas), plus district adjacency.
   - Outputs:
     - place tables: locations, lots, sub-sections, sections, districts, zones, boroughs, adjacency
     - `calendar.csv` (day, month, quarter, year)
     - `observations_daily.csv`, `observations_monthly.csv`, `observations_yearly.csv`
     - hand-built `suspensions.csv`, `containerization.csv` and `rule_changes.csv`
     - `hypotheses.csv`
   - Check: every node type has a path to the KPI.
4. **Library.**
   - Copy `kg/`, `run.py` and `visualize.py` from project-kg.
   - Drop personas and decisions; add the day grain, rolling day windows and `lag_days`.
   - Replace the pharma tools with the tools in README §7; write `config/*.json`.
   - Add a load check that refuses a metric with no path to the KPI.
   - Check with local function calls only.
5. **Hypothesis tests.** `analysis/test_hypotheses.py` fits each hypothesis as a panel regression (district and date fixed effects, the hypothesis's lag in days, for its KPI). Rule and program drivers get interrupted time series or difference-in-differences instead. It writes the estimate, interval and verdict to `data/hypothesis_evidence.csv`. Hand-check two of them.
6. **Skills and eval.** Write the workflow skills, and `eval/experiments.yaml` with expected answers computed from the data. Running the agent or grader is a separate, explicit step.
7. **Feature hand-off.** Test the §4 features on project-311's sanitation head with a time-based split, as a separate decision.

Environment: its own venv at `project-trash/.venv` (anthropic, networkx, pandas, pyarrow, pyyaml, requests, geopandas, statsmodels). API key: `ANTHROPIC_KEY` from the environment or the keys file project-kg uses.

## 8. Open questions
- KPI set: the six in §2 (default)? Litter Basket Request (new or replacement baskets) is a request, not a problem. Keep it in litter_basket, or drop it?
- Street Sweeping and Lot Condition: add them as KPIs later?
- Static drivers explain levels, but few drivers explain within-place weekly changes beyond weather and the calendar. Should step 5's panel tests focus on the leading drivers (holidays, ASP days, snow, heat, rain, moving days, rule dates)?
- MN9 suggests Empire Bins cut Missed Collection (-31% against the rest of Manhattan), which DSNY's report doesn't mention. Re-check when BK2 rolls out (fall 2026).
- Joint interest areas (parks, airports): keep them as districts with `kind=special` (default), or drop them?
- Hand-built tables: confirm the snow-suspension days (not yet in the table; snow is proxied by snowfall) and the MN9 and BK2 phase dates before step 3.

## Sources
- project-kg: README and code. project-311: code, `conf/base/parameters.yml`, `docs/delta-eda.md`.
- NYC Open Data metadata, `https://data.cityofnewyork.us/api/views/<id>.json`; live SoQL counts on `erm2-nwe9`.
- Databook: https://databook.nyc/about/methods, https://databook.nyc/mcp, https://databook.nyc/districts
- DSNY: statistics https://www.nyc.gov/site/dsny/resources/statistics.page; missed collection rules https://www.nyc.gov/site/dsny/collection/residents.page; containerization https://www.nyc.gov/assets/dsny/downloads/collection/containerization/residential-containerization/m9-pilot-containerization-results-20260821.pdf and https://www.nyc.gov/mayors-office/news/2026/04/mayor-mamdani-takes-major-step-toward-citywide-trash-containeriz.html; rats and containerization https://www.nyc.gov/site/dsny/news/25-039/nyc-rats-fleeing-an-incredible-12-straight-months-
- Scorecard: https://www.nyc.gov/site/operations/performance/scorecard-street-sidewalk-cleanliness-ratings.page
- City Council clean streets: https://council.nyc.gov/data/clean-streets/
- Reporting bias: https://arxiv.org/pdf/1710.02452; https://marroninstitute.nyu.edu/papers/estimating-reporting-bias-in-311-compliant-data
- DOT ASP calendars: https://www.nyc.gov/html/dot/downloads/pdf/asp-calendar-2025.pdf; https://www.nyc.gov/html/dot/html/motorist/alternate-side-parking.shtml
- Disorder and littering: Keizer et al. 2008 https://pubmed.ncbi.nlm.nih.gov/19023045/; Schultz et al. 2013 https://csusm-dspace.calstate.edu/bitstream/handle/10211.3/199446/Schultz201335.pdf
- Illegal dumping: Hohl et al. 2023 https://www.fs.usda.gov/nrs/pubs/jrnl/2023/nrs_2023_hohl_001.pdf; UK FixMyStreet https://www.sciencedirect.com/science/article/abs/pii/S0264275125001921; EPA R5 guide https://www.epa.gov/system/files/documents/2026-09/epa_r5_illegal-dumping-prevention-guide_083126_sept-2026-update_0.pdf; St. Louis https://stlouis-mo.gov/government/departments/mayor/initiatives/resilience/equity/opportunity/neighborhoods/illegal-dumping.cfm; PAYT https://archive.epa.gov/wastes/conserve/tools/payt/web/html/top8.html
- European cities: Amsterdam https://openresearch.amsterdam/image/2025/9/30/case_01_clean_inner_city_10_final_report_restricted-441277595.pdf and https://www.hollandtimes.nl/2024-edition-6-september/amsterdam-continues-to-fight-waste-collection-problems/; Paris https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10132669/; open spaces 2026 https://journals.sagepub.com/doi/10.1177/0734242X261441101; Australia https://iopscience.iop.org/article/10.1088/1748-9326/ac5690
- DSNY rules: https://www.nyc.gov/site/dsny/collection/residents/collection-laws-residents.page; https://www.nyc.gov/site/dsny/collection/containerization/empire-bins-faq.page; https://www.6sqft.com/nyc-announces-6-more-districts-to-fully-containerize-trash-by-end-of-2027/?p=236927
