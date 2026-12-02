# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

NYC 311 trash knowledge graph with two services sharing one `conf/`: a nightly kedro refresh (`src/insights`) and a Claude chat agent (`src/chat`) that only reads the refresh's final layer. README.md is the high-level overview; the full reference is in `docs/` (DS.md for data, the graph and the model; AGENTIC.md for the agent; DEPLOY.md for deployment). This file covers how to work here.

## Commands

Use the project venv: `.venv/bin/python`, `.venv/bin/kedro`.

```bash
.venv/bin/kedro run # default: raw → intermediate → score → final (pulls every source; needs a trained model)
.venv/bin/kedro run --pipelines train # refit the block model (~8 min, 2.4 GB at 2 threads)
.venv/bin/kedro run --pipelines validate # held-out-block validation (~10 min); rerun after any model or feature change
.venv/bin/kedro run --pipelines intermediate,score,final # rebuild without pulling
.venv/bin/kedro run --pipelines final # republish final tables and business rules only
.venv/bin/python -m chat.run --ask "Which blocks in Bushwick are most likely to get dumping calls?" --trace # one ungraded question, with tool calls
.venv/bin/python -m chat.run --only 3 12 13 # selected eval questions (1-based)
.venv/bin/python -m chat.run # full eval, 28 questions, ~$2.30
PORT=8091 .venv/bin/python -m chat.web # web page locally (8080 is taken by a local Airflow)
docker build -t trash-chat:test . # image check before a deploy
```

There are no unit tests or linter. The eval in `eval/experiments.yaml` is the test suite: each question has an expected behaviour, and `claude-opus-5-5` grades the answer. To test a tool without API cost, import it from `src/` and call it: `from chat.tools import tool_rank_blocks_by_chance`. Do this at block, district, borough and city level after any change to the chat.

Model training, `chat.run` and anything else that calls the Anthropic API cost money or take time. Run them only when asked, or to verify a change the user asked for, and say what a run costs before starting it.

## Architecture

- **One config for both services.** `src/chat/conf.py` builds kedro's `OmegaConfigLoader` with the same `CONFIG_LOADER_ARGS` as `src/insights/settings.py`, so the chat reads the catalog and parameters exactly as kedro does.
  - `CONF_ENV` (chat) or `--env` (kedro) selects `local` (default, `data/`) or `fly` (Tigris, `s3://${env:BUCKET_NAME}/...`).
  - `${env:NAME}` is a custom resolver.
  - Environments soft-merge over `base`.
- **The final layer is the only contract.** The chat loads `final_*` datasets at startup and never reads raw, intermediate or model data.
  - Each refresh overwrites every layer in place, with no run folders.
  - On Fly the nightly job then calls `/api/admin/reload`, and the chat restarts on the new data.
- **Pipelines:** kedro 1.8 loads pipelines lazily, so `pipeline_registry.py` registers them explicitly instead of using `find_pipelines`.
- **Places:** City → Borough → District are networkx nodes; tax blocks (28,737, `bbl // 10000`, ids like `BK-03212`) and sites (addresses with requests in the last 28 days) are tables below them, looked up with precomputed child maps in `src/chat/graph.py`. A call's block comes from its `bbl`, or the nearest lot within 60 m for counts only; the model learns from `bbl`-placed calls.
- **Block model:** one pooled XGBoost binary classifier; rows are (block, week *t*, call type), the label is at least one call in the 28 days from *t*. `pipelines/intermediate/features.py` keeps calls and permits as sorted `entity × W + week` keys, and `materialize` builds features for any rows on demand (one function per factor in `FEATURE_BLOCKS`, checked against the feature map). Training streams a uniform 10% sample through `xgb.DataIter` into a `QuantileDMatrix` to stay within 4 GB. `train` runs on Mondays (or when no model exists), `score` nightly, `validate` by hand or when no summary exists (`scripts/nightly.sh`).
- **Explanations come from SHAP, in chance terms, filtered by business rules.**
  - `score` sums SHAP by factor for every block, type and period (previous month, month, next 28 days); `apply_driver_rules` (`pipelines/final/nodes.py`) turns each into chance points `c = σ(m) − σ(m − φ)` and marks it surfaced per `driver_rules`: minimum relative push, events present and pushing their logical direction, weather unusual, baselines matching the block's level against the median block in its district.
  - `place_aggregates` adds surfaced contributions over a place's blocks as expected blocks (`final_place_explain`); the sum of chances is the place's blocks expected to get a call.
  - `src/chat/model_view.py` reads only surfaced contributions, split into `raising` and `lowering`.
- **Factor roles drive wording.** Every factor has a role in conf (`driver`, `baseline`, `prior_trend`, `call_type`, `season`) and a readable `name` and `explains`. Prior trends and the call type are never shown to the agent.
- **Names.** Internally, KPIs are `tgt_` and features are `ft_`. `src/chat/names.py` maps them to readable names at the tool boundary, so tools return and accept names only.
- **Agent flow** (`src/chat/agent.py`):
  1. `ask_stream` runs `client.beta.messages.tool_runner` (`claude-sonnet-5-5`). The agent loads a skill first (`src/chat/skills/*.md`, injected via `load_skill`), then calls tools.
  2. A style editor (`client.messages.stream`) rewrites the draft and streams it.
  3. `format_check` enforces the sentence limit and the banned words, and `fit_format` repairs failures.
  - `ask()` wraps `ask_stream` for the CLI and the eval.
  - Each call gets its own tool trace (`make_tools(trace)`). Keep it that way: no module-level mutable state in the agent, because several users chat at once.
- **Charts and maps** (`src/chat/visuals.py`, `static/visuals.js`, `docs/AGENTIC.md` section 6): the agent calls `show_visual` where a skill's Visual line says; the server builds the spec from the same functions the tools use, never from the agent's numbers. `traced` keeps the spec on the trace and gives the agent one line; `ask_stream` sends a `visual` event after the answer. At most one per answer, refused when too thin or too dense, and the answer never mentions it. Maps use `final_district_shapes`, served by `/api/shapes`.
- **Web** (`src/chat/web/`): FastAPI, NDJSON streaming, plain-JS page with no build step, NYC blue `#0039a6` and orange `#ff6319`.
  - The page is a block map (`static/map.js`, MapLibre vendored in `static/vendor/`) with the Dumpy chat on the right. `src/chat/map_view.py` serves each layer's value and colour class per block and a block's card from the same functions as the tools; layers, colours, quantiles and card weeks are in `chat.map`. The outlines come from `final_block_shapes` (pipeline: `raw_block_shapes` → `blocks.block_shapes`); values are aligned with the outlines' ids and carry their version. `app.py` stamps every `/static/` link in the pages with a hash of the static files, so never cache an unversioned page or asset.
  - The bot is Dumpy, the mascot: `static/dumpy.png` is a transparent, resized copy of `docs/images/dumpy.png` (`docs/` isn't in the image). Every answer is his speech bubble. While he works, the page shows `TOOL_STATUS` lines and rotating NYC sayings (`SAYINGS` in `chat.js`); answers themselves keep the house style.
  - Only the chat needs the PIN (`/api/chat`, `/api/reset`): the map and its data are public, and the chat panel shows a PIN form before the first question. PIN cookie signed with a key derived from `CHAT_PIN`.
  - 3-attempt IP lockout, persisted to `<logs>/pin_attempts.json`.
  - Conversations are in memory, so the chat must run on one machine.
  - One JSON log per turn in `<logs>/chat/<date>/`.
- **Deploy** (`docs/DEPLOY.md`):
  - `trash-chat`: Fly app, `fly deploy --app trash-chat --ha=false`.
  - `trash-refresh`: one machine named `nightly`, with no Fly schedule (Fly can't pick a time of day). `.github/workflows/nightly-refresh.yml` starts it at 05:00 UTC; `sh scripts/deploy_refresh.sh` rebuilds it.
  - `data_window.end` is two days back in New York time: NYC publishes 311 data around 9:40 pm with that day only partly filled, so `yesterday` would undercount the last day.
  - Both share one image (CPU-only xgboost) and one Tigris bucket.

## Rules the user has set

**How the chat answers.** These rules are enforced in `STYLE`/`BANNED` in `agent.py`, the skills and the eval expectations; keep all three in step.
- At most 3 sentences: what is happening (measure and peer median), then why.
- Explain only with factors pushing in the direction asked about.
- Districts are named by neighbourhood, blocks by their streets.
- State drivers as causes. Never mention a model, SHAP, predictions, attribution or a "typical volume", and use no quotation marks.
- A block's typical conditions (and a place's typical conditions of its blocks) are worded "due to", never "adds".
- What lies ahead is a block's "chance" of a call, or a place's blocks expected to get a call. Never "risk" (it is in `BANNED`).

**Scope.**
- Queries go from the city down to blocks (counts for the last 13 weeks, chances for the next 28 days), plus sites (addresses) with request-level calls for the last 28 days only. "Why" is explained per block and rolls up to places as expected blocks.
- Comparisons are a rolling week or month against the window just before, with no year baselines.
- No status labels (problem, on or off track), and never invent measures such as a "performance score".
- "Worst" means calls per 1,000 residential units for districts and boroughs, and request count for blocks and addresses. "Most likely" means a block's chance in the next 28 days.

**Business rules** live in `conf/base/parameters_insights.yml` (`driver_rules`), never in code. Back a new rule with evidence in `notebooks/block_rules.ipynb`.

**Adding a driver:**
1. Write its feature function and add it to `FEATURE_BLOCKS`.
2. Map its features, `name`, role and `explains` in `parameters_insights.yml`.
3. Add a `driver_rules` entry if it needs one.

**Do not change:**
- `src/chat/grader.py` and the grader model (Opus). The user wants accurate grades over cheaper ones.
- `docs/AWS.md`, which is the user's own note.
- The reference projects in `~/code` (project-kg, project-311, project-weather-dumb, project-recommendation), which are read-only.

**Notebooks:** no code comments, simple matplotlib, no local paths in outputs (strip kedro's log outputs after `nbconvert --execute`; the kernel is `project-trash`). Engineering notes (memory, runtime, environment) go in `docs/DEPLOY.md`, not notebook prose.

**Secrets:**
- They live in `conf/local/` (gitignored and Docker-ignored): `parameters_local.yml` (keys file path, PIN), `tigris.env`, `cron.env`.
- On Fly they are secrets. Never print their values: pipe files into `fly secrets import` rather than using `fly secrets set NAME=value`.
- Never commit `conf/local/`, `data/` or `logs/`.

**Git:** commit only when asked. The user pushes.

## Keeping the README and portfolio in sync

After a major change, update both documents in the same task, without waiting to be asked. A major change is any of these:
- a new or removed KPI, driver or feature;
- a model change or new validation scores;
- a new or changed business rule;
- a new tool or skill, or a change to the answer style;
- a full eval run with new results;
- a deployment or architecture change.

| Document | Path | What to update |
|---|---|---|
| README | `README.md` | High level, for a general reader: the example answers, at a glance, what it knows, how well it predicts, what drives the calls, the eval summary and limitations. Detail belongs in `docs/`, not here |
| Portfolio | `/home/zaccosenza/code/portfolio/projects/knowledge-graph-agent/index.qmd` | The same facts, in the portfolio's style: first person, narrative, bold lead-ins, `**Figure N.**` captions, an "Assumptions and Limitations" list |
| Data science reference | `docs/DS.md` | Any change to sources, windows, targets, features or `driver_rules`, with counts and thresholds from the current build |
| Agent reference | `docs/AGENTIC.md` | Any change to the agent loop, prompts, skills, tools, charts and maps, style checks, models or eval results |
| Deploy guide | `docs/DEPLOY.md` | Any change to apps, secrets, machines or commands |

How:
- **Numbers come from artifacts, never from memory.**
  - Validation: `data/03_model/validation_summary.json`.
  - Eval: the latest `logs/log_*.json` (`summary`, plus per-result `seconds`, `cost`, `tool_calls`, `skill`).
  - Row counts: the final tables.
  - Keep README, portfolio and eval figures identical.
- **Images.** All in `docs/images/`. The README shows only Dumpy (`dumpy_small.png`, a transparent copy of the user's `dumpy.png`), the validation chart and the driver-links heatmap; `docs/DS.md` shows the heatmap and the six SHAP beeswarms.
  - SHAP plots: copy from `data/03_model/shap/`.
  - Validation chart and heatmap: re-execute `notebooks/block_model.ipynb` (`jupyter nbconvert --execute --inplace`) and extract its first two PNGs, so the plots match the current model.
  - The portfolio uses `validation.png`, `drivers_by_call_type.png`, `shap_missed_collection.png` and `dumpy.png` (a copy of `dumpy_small.png`); copy updated versions into its folder.
- **Check the portfolio:** `quarto render projects/knowledge-graph-agent/index.qmd` from `/home/zaccosenza/code/portfolio`. Diagrams there use Quarto `{mermaid}` blocks; in the README they use GitHub `mermaid` blocks.
- **Wording:** describe drivers as causes, as the chat does, and keep the limitations honest: SHAP associations, a small self-written eval, one weather station, history-dominated predictions.
- **Links:** live site https://trash-chat.fly.dev (the map is open; asking Dumpy needs a PIN), code https://github.com/ZacharyCosenza/project-trash.
