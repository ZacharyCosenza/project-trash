# Trash Knowledge Graph

<img src="docs/images/dumpy_small.png" alt="Dumpy, a blue and orange NYC litter basket with googly eyes" width="120" align="right">

Meet **Dumpy**, a New York litter basket with something to say. Ask him plain questions about the city's 311 trash complaints and get short answers backed by data: what is happening, where, why, and what is likely next, from the whole city down to a single block.

**Live:** [trash-chat.fly.dev](https://trash-chat.fly.dev) (the map is open; asking Dumpy needs a PIN) · **Code:** [ZacharyCosenza/project-trash](https://github.com/ZacharyCosenza/project-trash)

> **How many Brooklyn blocks are expected to get a missed collection call in the next 28 days?**
> About 602 of Brooklyn's 7,598 blocks are expected to get a missed collection call in the next 28 days, compared with 665 expected over the last 4 weeks, when 619 blocks did get a call. The drop comes from the time of year, which removes about 15 expected blocks, and from rainfall (47.3 mm at Central Park over the previous 4 weeks), which removes about 9. Rain changes how well bags hold up on the curb and how much time people spend outdoors.

> **Why is illegal dumping so high in East New York compared with other Brooklyn districts?**
> East New York and Starrett City (Brooklyn 5) had 150 illegal dumping calls over the last four weeks, which is 1.96 per 1,000 residential units, the highest of Brooklyn's 18 districts against a district median of 0.87. This higher level is due to the typical conditions of its blocks, which have more vacant or industrial land, at 0.053 of tax lots against 0.04 citywide, and that kind of land attracts illegal dumping.

## At a glance

| | |
|---|---|
| **Covers** | Six kinds of trash complaint, from 2022 to two days ago, across 5 boroughs, 59 community districts, 28,737 tax blocks and every tax-lot address |
| **Answers** | What changed, where it is worst, why it is high or rising, and which blocks are most likely to get a call in the next 28 days |
| **The page** | A map of all 28,736 tax blocks, coloured by any 311 trash call type (recent calls, their 4-week change, or the 28-day chance of a call) or by a feature that varies by place, with the data's refresh time. Click a block for its recent calls and chance of a call, and ask Dumpy about it in the panel on the right |
| **Refreshed** | Every night from NYC Open Data and a weather archive; the model is retrained weekly |
| **Built with** | Kedro, XGBoost and SHAP for the data and model; a Claude agent with tools for the chat; FastAPI on Fly.io |
| **Kind of tool** | Analytics: numbers against a comparison. Nothing is labelled a problem, on track or off track |

## How it works

```mermaid
flowchart LR
  SRC["NYC Open Data<br/>+ weather<br/>8 sources"] --> REF["Nightly refresh<br/>builds the graph,<br/>scores every block,<br/>applies business rules"]
  REF --> TAB[("Published<br/>tables")]
  Q["Your question"] --> AG["Claude agent<br/>picks a skill,<br/>calls tools"]
  TAB --> AG
  AG --> ED["Style editor<br/>and checks"]
  ED --> A["Answer in<br/>2–3 sentences"]
```

1. **Each night, a pipeline rebuilds everything.** It pulls every source in full, ties each complaint to its block and district, and works out every block's chance of a call of each type in the next 28 days. It then explains that chance factor by factor and adds blocks up into districts, boroughs and the city.
2. **Business rules decide which reasons can be cited.** A holiday can only explain fewer calls, not more. A block's building mix is only a reason if the block has more of it than the median block in its district.
3. **The chat only looks things up.** A Claude agent picks a workflow (a skill) for the question and calls tools over the published tables. A second pass rewrites the draft into a short, plain answer that uses only numbers the tools returned.

## What it knows

```mermaid
flowchart LR
  CITY["New York City"] --> BORO["5 boroughs"] --> DIST["59 community<br/>districts"] --> BLOCK["28,737<br/>tax blocks"] --> SITE["Addresses with<br/>recent requests"]
```

```mermaid
pie showData title 311 trash complaints in 2025, by type
  "Dirty condition" : 60583
  "Missed collection" : 42977
  "Illegal dumping" : 38455
  "Residential disposal" : 16336
  "Litter basket" : 5273
  "Commercial waste" : 3617
```

**What can raise or lower calls (13 drivers):**

| Group | Drivers |
|---|---|
| Weather | Temperature, rainfall, wind, snowfall |
| Calendar | DSNY holidays, alternate side parking suspensions, moving days |
| The block itself | Size and land use, small-building share, vacant or industrial land, restaurants, litter baskets |
| Around it | Construction permits, district refuse tonnage |

## How well it predicts

For every block, the model gives the chance of at least one call of each type in the next 28 days. On blocks it never saw in training, it ranks the blocks that do get a call higher than a simple baseline does (each block's own calls over the last 13 weeks) for all six types, by 10–52% in average precision.

![Held-out blocks: model against the baseline](docs/images/validation.png)

Its chances are also calibrated: summed over blocks, they come within 2–10% of the number of blocks that actually got a call. That is why a district can report "about 30 blocks expected to get a call".

## What drives the calls

![Typical push on a block's chance by factor and call type](docs/images/drivers_by_call_type.png)

- **A block's size and land use matter most** among the reasons the chat can cite, followed by the time of year.
- **Warm weeks raise calls, and cold weeks lower them**, most for litter baskets and dirty conditions.
- **Restaurants matter for commercial waste**, and litter baskets for litter basket complaints.
- **Recent calls carry most of each prediction** but are never given as a reason: a complaint's own history doesn't explain it.

## How the chat answers

| Rule | Why |
|---|---|
| At most three sentences: what is happening, with its measure and comparison, then why | Short enough to act on |
| Only reasons pushing the way the question asks | A "why is it high" answer shouldn't list what lowers it |
| Comparisons are a rolling week or month against the one before | Recent change is what the data answers well |
| "Worst" means calls per 1,000 homes for places, and request counts for blocks and addresses | No invented scores |
| Districts named by neighbourhood, blocks by their streets | Readable without codes |

**Dumpy draws, sometimes.** When a picture helps, one chart or map appears under the answer: a line for a KPI over time, bars for what raises it, a top-5 ranking with the place asked about in orange, or a map that zooms from the whole city to the district, with the likeliest blocks numbered. The server draws it from the data, never from numbers the model writes, and most answers get none.

**Evaluation:** 21 test questions, each graded against an expected answer by a separate Claude model.

| Measure | Latest full run |
|---|---|
| Answers passed | 15 of 21 (all six misses were about style, not numbers) |
| Workflow chosen correctly | 20 of 21 |
| Time per question | 5.7 s median |
| Cost per question | About $0.06 |

## Limitations

- **Reasons are associations.** SHAP values show what the model leans on, not proven causes.
- **Complaints measure reporting as well as conditions.** A high count can mean an engaged neighbourhood as well as a dirty one.
- **Recent history dominates the predictions.** The other factors adjust them.
- **Weather comes from one station** (Central Park) for the whole city.
- **The eval is small and self-written.** Each question was run once, and the grader hasn't been checked against human labels.

## Run it locally

```bash
python -m venv .venv && .venv/bin/pip install -e .
.venv/bin/kedro run --pipelines raw,intermediate,train,score,final # pull, build, train and publish (about 25 minutes)
.venv/bin/python -m chat.run --ask "Which blocks in Bushwick are most likely to get dumping calls?"
PORT=8091 .venv/bin/python -m chat.web # the chat page on http://127.0.0.1:8091
```

The chat needs a Claude API key in `ANTHROPIC_KEY`, or a keys file named in `conf/local/parameters_local.yml`.

## Documentation

| Document | Covers |
|---|---|
| [docs/DS.md](docs/DS.md) | Data sources and windows, the knowledge graph, the target, all 91 features, validation, SHAP, driver links and the business rules |
| [docs/AGENTIC.md](docs/AGENTIC.md) | The agent loop, prompts, skills, the 17 tools, style checks, charts and maps, logs and the full eval |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Fly.io and Tigris, the nightly run, configuration, secrets, start-up and maintenance |
| [notebooks/block_model.ipynb](notebooks/block_model.ipynb) | Features, validation, calibration, driver links and SHAP |
| [notebooks/block_rules.ipynb](notebooks/block_rules.ipynb) | The evidence behind each business rule |

## Repository layout

| Path | Holds |
|---|---|
| `src/insights/` | The nightly kedro pipeline: `raw`, `intermediate`, `model` (train, score, validate), `final` |
| `src/chat/` | The agent, its tools and skills, the eval runner and the web page |
| `conf/` | All configuration, shared by both: data windows, metrics, model, business rules, chat settings |
| `eval/` | The 21 test questions with expected behaviour |
| `scripts/`, `.github/workflows/` | The nightly run and the cron that starts it |
| `Dockerfile`, `fly.toml` | The image and the chat app |
| `docs/`, `notebooks/` | The detailed references and analysis above |
