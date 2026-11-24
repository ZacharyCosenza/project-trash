# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

NYC 311 trash knowledge graph with two services sharing one `conf/`: a nightly kedro refresh (`src/insights`) and a Claude chat agent (`src/chat`) that only reads the refresh's final layer. README.md is the full reference; this file covers how to work here.

## Commands

Use the project venv: `.venv/bin/python`, `.venv/bin/kedro`.

```bash
.venv/bin/kedro run # full refresh: raw → intermediate → model → final (pulls every source)
.venv/bin/kedro run --pipelines intermediate,model,final # rebuild without pulling (~70 s; retrains the model)
.venv/bin/kedro run --pipelines final # republish final tables and business rules only
.venv/bin/kedro run --nodes ft_snowfall_cm # one feature block
.venv/bin/python -m chat.run --ask "Why is dumping high in BK 5?" --trace # one ungraded question, with tool calls
.venv/bin/python -m chat.run --only 3 12 13 # selected eval questions (1-based)
.venv/bin/python -m chat.run # full eval, 18 questions, ~$1.30
PORT=8091 .venv/bin/python -m chat.web # web page locally (8080 is taken by a local Airflow)
docker build -t trash-chat:test . # image check before a deploy
```

There are no unit tests or linter. The eval in `eval/experiments.yaml` is the test suite: each question has an expected behaviour, and `claude-opus-5-5` grades the answer. To test a tool without API cost, import it and call it: `from chat.tools import tool_rank_entities_by_change`.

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
- **Features:** one block node per factor (`FEATURE_BLOCKS` in `pipelines/intermediate/features.py`) adds `ft_` columns to a district × week spine. `assemble_features` refuses any mismatch with the feature map in `parameters_insights.yml` (model_features).
- **Explanations come from SHAP, filtered by business rules.**
  - `final_insights` holds one row per district, grain, period, KPI and feature, with `shap`, `surfaced` and `surface_reason`.
  - `apply_driver_rules` (`pipelines/final/nodes.py`) applies `driver_rules` from conf: minimum push, events present and pushing their logical direction, weather and permits unusual (p20–p80), baselines matching the district's level.
  - `src/chat/model_view.py` reads only surfaced contributions, split into `raising` and `lowering`.
- **Factor roles drive wording.** Every factor has a role in conf (`driver`, `baseline`, `prior_trend`, `season`) and a readable `name` and `explains`. Prior trends are never shown to the agent.
- **Names.** Internally, KPIs are `tgt_` and features are `ft_`. `src/chat/names.py` maps them to readable names at the tool boundary, so tools return and accept names only.
- **Agent flow** (`src/chat/agent.py`):
  1. `ask_stream` runs `client.beta.messages.tool_runner` (`claude-sonnet-5-5`). The agent loads a skill first (`src/chat/skills/*.md`, injected via `load_skill`), then calls tools.
  2. A style editor (`client.messages.stream`) rewrites the draft and streams it.
  3. `format_check` enforces the sentence limit and the banned words, and `fit_format` repairs failures.
  - `ask()` wraps `ask_stream` for the CLI and the eval.
  - Each call gets its own tool trace (`make_tools(trace)`). Keep it that way: no module-level mutable state in the agent, because several users chat at once.
- **Web** (`src/chat/web/`): FastAPI, NDJSON streaming, plain-JS page with no build step, NYC blue `#0039a6` and orange `#ff6319`.
  - PIN cookie signed with a key derived from `CHAT_PIN`.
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
- Districts are named by neighbourhood.
- State drivers as causes. Never mention a model, SHAP, predictions, attribution or a "typical volume", and use no quotation marks.
- A district's typical conditions are worded "due to", never "adds".

**Scope.**
- Queries are at district level, plus sites (addresses) with request-level calls for the last 28 days only.
- Comparisons are a rolling week or month against the window just before, with no year baselines.
- No status labels (problem, on or off track), and never invent measures such as a "performance score".
- "Worst" means calls per 1,000 residential units for places, and request count for addresses.

**Business rules** live in `conf/base/parameters_insights.yml` (`driver_rules`), never in code. Back a new rule with evidence in `notebooks/driver_rules.ipynb`.

**Adding a driver:**
1. Write its block function and add it to `FEATURE_BLOCKS`.
2. Map its features, `name`, role and `explains` in `parameters_insights.yml`.
3. Add a `driver_rules` entry if it needs one.

**Do not change:**
- `src/chat/grader.py` and the grader model (Opus). The user wants accurate grades over cheaper ones.
- `docs/AWS.md`, which is the user's own note.
- The reference projects in `~/code` (project-kg, project-311, project-weather-dumb, project-recommendation), which are read-only.

**Notebooks:** no code comments, simple matplotlib, no local paths in outputs. Engineering notes (solver, runtime, environment) go in `docs/NOTES.md`, not notebook prose.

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
| README | `README.md` | The matching section: 1 Data, 2 Knowledge graph, 3 Model/features/rules, 4 Chat (including the Validation tables), 5 Engineering and deployment. Tables over prose |
| Portfolio | `/home/zaccosenza/code/portfolio/projects/knowledge-graph-agent/index.qmd` | The same facts, in the portfolio's style: first person, narrative, bold lead-ins, `**Figure N.**` captions, an "Assumptions and Limitations" list |
| Deploy guide | `docs/DEPLOY.md` | Any change to apps, secrets, machines or commands |

How:
- **Numbers come from artifacts, never from memory.**
  - Validation: `data/03_model/validation_summary.json`.
  - Eval: the latest `logs/log_*.json` (`summary`, plus per-result `seconds`, `cost`, `tool_calls`, `skill`).
  - Row counts: the final tables.
  - Keep README, portfolio and eval figures identical.
- **Images.** The README shows only the validation chart, the driver-links heatmap and the six SHAP beeswarms, all in `docs/images/`.
  - SHAP plots: copy from `data/03_model/shap/`.
  - Validation chart and heatmap: re-execute `notebooks/ml_model.ipynb` into a scratch copy (`jupyter nbconvert --execute`) and extract the PNGs, so the plots match the current model.
  - The portfolio uses `validation.png`, `drivers_by_call_type.png` and `shap_missed_collection.png`; copy updated versions into its folder.
- **Check the portfolio:** `quarto render projects/knowledge-graph-agent/index.qmd` from `/home/zaccosenza/code/portfolio`. Diagrams there use Quarto `{mermaid}` blocks; in the README they use GitHub `mermaid` blocks.
- **Wording:** describe drivers as causes, as the chat does, and keep the limitations honest: SHAP associations, a small self-written eval, one weather station.
- **Links:** live site https://trash-chat.fly.dev (PIN required), code https://github.com/ZacharyCosenza/project-trash.
