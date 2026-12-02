# Agentic tool use: how the chat answers

How the chat agent turns a question into an answer: the prompt layers it reads, the skills and tools it calls, how its answers are held to the house style, and how it is evaluated. The code is in `src/chat/`, and its settings are in [conf/base/parameters_chat.yml](../conf/base/parameters_chat.yml). The tools only look values up in the final layer, so the data and model behind them are in [DS.md](DS.md) and the hosting is in [DEPLOY.md](DEPLOY.md). Figures are from the latest full eval (2026-11-25, data through 2026-11-15).

| Section | Covers |
|---|---|
| [1. One question, end to end](#1-one-question-end-to-end) | The loop from question to streamed answer, the model calls and the stream events |
| [2. What the agent reads](#2-what-the-agent-reads) | The system prompt, skills, tool definitions and the guidance inside tool results |
| [3. Skills](#3-skills) | The seven workflows and the tools each one uses |
| [4. Tools](#4-tools) | The 17 tools, what they read, and the contract every tool follows |
| [5. Holding the answer to the house style](#5-holding-the-answer-to-the-house-style) | The rules, the style editor, the format check and a worked example |
| [6. Charts and maps](#6-charts-and-maps) | The visuals under an answer: when they appear, how they are built from data, and how the page draws them |
| [7. Conversations, concurrency and logs](#7-conversations-concurrency-and-logs) | History, per-question traces, tracing and log files |
| [8. Evaluation](#8-evaluation) | The question set, the grader and the latest results |
| [9. Changing the agent](#9-changing-the-agent) | Adding a tool, skill or visual, changing the style, and testing without API cost |

## 1. One question, end to end

```mermaid
sequenceDiagram
  participant U as Browser or CLI
  participant W as web/app.py or run.py
  participant A as agent.py ask_stream
  participant C as Claude Sonnet 5.5
  participant T as tools.py
  participant D as Final layer (in memory)

  U->>W: question
  W->>A: question + last 6 turns
  A->>C: system prompt, tools, messages
  loop tool runner, until Claude stops calling tools
    C->>T: tool_use (load_skill first)
    T->>D: look up counts, scores, explanations
    D-->>T: rows
    T-->>C: JSON result (names only)
    A-->>U: status line, e.g. Findin' the likeliest blocks
  end
  C-->>A: draft answer
  A->>C: style editor: question + tool results + draft + house style
  C-->>U: edited answer, streamed
  A->>A: format_check
  opt check fails
    A->>C: repair (up to 2 tries)
    A-->>U: replace with the repaired answer
  end
  opt show_visual was called
    A-->>U: chart or map spec, drawn under the bubble
  end
  A-->>W: answer, draft, trace, visual, tokens, cost
  W->>W: one log file per turn
```

| Step | Where | What happens |
|---|---|---|
| 1. Agent loop | `ask_stream` in [agent.py](../src/chat/agent.py) | `client.beta.messages.tool_runner` runs Claude with the system prompt, the tools and the conversation. It calls tools until it writes a reply. Each `tool_use` becomes a status line on the page |
| 2. Draft | the runner's last message | Its text is the draft. A refusal or empty reply gives `(no answer)` |
| 3. Style edit | `client.messages.stream` | A second call rewrites the draft to the house style, with every tool result (except `load_skill`, up to 20,000 characters each) as evidence. This is the text the user sees streaming |
| 4. Format check | `format_check` | Counts sentences, checks it is one paragraph, and looks for banned words and quotation marks |
| 5. Repair | `fit_format` | Runs only if the check fails: up to 2 more edits, then the page swaps in the repaired text |
| 6. Result | the `done` event | Answer, draft, tool trace, tokens, cost and stop reason, for the log and the eval |

### Model calls

| Call | Model | Effort | Max tokens | Setting |
|---|---|---|---|---|
| Agent (tool loop) | `claude-sonnet-5-5` | medium | 16,000 | `chat.agent` |
| Style editor and repair | `claude-sonnet-5-5` | low | 2,000 | `chat.answer_format` |
| Grader (eval only) | `claude-opus-5-5` | low | 4,000 | `chat.grader` |

The agent call also turns on the API's server-side fallback (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`). A typical question uses about 25,000–27,000 input tokens and 500 output tokens over every call, for about $0.06.

### Stream events

`ask_stream` yields events, and the web page receives them as NDJSON lines from `POST /api/chat`.

| Event | When | The page |
|---|---|---|
| `status` | For each tool call | Shows the tool's line from `TOOL_STATUS`, in Dumpy's New York voice ("Casin' the block", "Seein' what's pushin' it"). Between events the page rotates NYC sayings every 2.5 s ("Walkin' here, walkin' here", "Waitin' on the G train") from `SAYINGS` in `static/chat.js`, and Dumpy wiggles until the answer starts |
| `text` | As the edited answer streams | Appends the delta |
| `replace` | After a repair | Replaces the whole answer |
| `visual` | After the answer, if `show_visual` built one | Draws the chart or map in a card under the bubble (section 6) |
| `done` | At the end | Shows cost and time (the web layer sends these two; the CLI and eval get the whole result) |
| `error` | If anything raises in the web handler | Shows "Something went wrong answering that" |

## 2. What the agent reads

The agent's instructions come in four layers, from general to specific. Only the first is always loaded; the others arrive as the agent works.

```mermaid
flowchart TB
  SYS["System prompt (agent.py RULES)<br/>scope, data window, naming, answer rules,<br/>skill index"] --> SKILL["Skill body (skills/*.md)<br/>loaded by load_skill: which tool for which<br/>question, how to read the result, an example"]
  SKILL --> DEF["Tool definitions (tools.py docstrings)<br/>what each tool returns, its arguments"]
  DEF --> OUT["Tool results<br/>numbers plus reading, how_to_read and note text<br/>that say how to use them"]
```

| Layer | Source | Carries | Loaded |
|---|---|---|---|
| System prompt | `RULES` + `skill_index()` in [agent.py](../src/chat/agent.py) | What the graph holds, the data window and "today", comparison windows, naming, what "worst" and "most likely" mean, the answer rules, and one line per skill | Every turn |
| Skill | [src/chat/skills/*.md](../src/chat/skills/) | Tools to use, numbered paths by question type, how to read the results, the answer shape and an example | When the agent calls `load_skill`, which the system prompt makes the first call |
| Tool definition | Each `tool_*` function's docstring and type hints | What it returns, each argument and its default | Every turn, as the tools list |
| Tool result | The JSON each tool returns | The numbers, plus guidance text: `reading` (how to read raising and lowering lists), `how_to_read`, `note` (small counts, windows clipped, an address explained by its block) and `error` with a `hint` | With each result |

**Dates in skills are filled in at start-up.** Skill files use placeholders that `_load_skills` replaces from the final layer's meta, so a skill always names the current windows:

| Placeholder | Example |
|---|---|
| `{data_start}`, `{data_end}` | 2022-01-01, 2026-11-15 |
| `{month_start}`, `{month_end}` | The last 4 model weeks: 2026-10-19 to 2026-11-15 |
| `{next_start}`, `{next_end}` | The next 28 days: 2026-11-16 to 2026-12-13 |

**Guidance travels with the data.** The tools phrase their output for the answer: typical conditions carry no size (`_hide_size`), so the agent can't say they "add" calls. Every explanation comes split into `raising` and `lowering`, so the agent picks the list that matches the question. Internal ids never appear (section 4).

## 3. Skills

A skill is a Markdown file with a `name` and `description` in its front matter and a workflow as its body. The descriptions form the skill index in the system prompt. The agent picks one by matching the question against those descriptions and loads it with `load_skill`.

```mermaid
flowchart LR
  Q["Question"] --> R{"load_skill"}
  R --> SC["summarize-changes"]
  R --> LO["locate"]
  R --> EX["explain-drivers"]
  R --> FC["forecast-next-month"]
  R --> DA["drill-to-address"]
  R --> EL["entity-lookup"]
  R --> TL["trust-and-lineage"]
  SC --> T1["rank_entities_by_change<br/>compare_kpi"]
  LO --> T2["rank_entities_by_change<br/>find_entities"]
  EX --> T3["diagnose_entity, list_drivers<br/>describe_metric, list_context_events"]
  FC --> T4["get_forecast<br/>rank_blocks_by_chance, list_drivers"]
  DA --> T5["locate_address, get_entity<br/>list_requests"]
  EL --> T6["get_entity, find_entities<br/>locate_address"]
  TL --> T7["describe_metric<br/>describe_schema"]
```

| Skill | Questions it covers | Example |
|---|---|---|
| summarize-changes | What changed this week or month, across places | What changed the most this week? |
| locate | Where it is happening; the worst or best borough, district, block or address | What is the worst block for illegal dumping in the Bronx this month? |
| explain-drivers | Why a KPI is high or low, why it rose or fell, what pushes it, where a driver raises calls, holidays and storms | Why is illegal dumping so high in East New York compared with other Brooklyn districts? |
| forecast-next-month | The most likely blocks, what is expected in the next 28 days, how many calls next week | Which blocks in Bushwick are most likely to get illegal dumping calls next month? |
| drill-to-address | What is going on at an address or on a block | What's going on at 957 Woodycrest Avenue in the Bronx? |
| entity-lookup | Where a place or block sits, its building mix, restaurants, vacant land and baskets | Which district does 1234 Broadway fall in? |
| trust-and-lineage | Definitions, sources, freshness, accuracy, known breaks, and declining what the data doesn't cover | How is residential disposal defined, and how current is the data? |

**A skill picks the path by the question.** For example, explain-drivers sends each kind of "why" to a different tool and tells the agent which part of the result to use:

| Question | Tool | Uses |
|---|---|---|
| Why is this block so likely to get calls? | `get_forecast` (view level) | The chance in the next 28 days, then `raising` |
| Why is it so high or low? | `diagnose_entity` | `level` against peers and `level_explained`, not the change |
| Why did it rise or fall? | `diagnose_entity` | `change` and `change_explained`, not the level; says no clear condition explains it when the matching list is empty or small |
| What is pushing it up? | `list_drivers` with a KPI | `raising` only |
| Where does a driver push calls up? | `list_drivers` with a driver | Districts in a borough or the city, blocks in a district |
| What drives a KPI in general? | `describe_metric` | `drivers_overall`: the top three to five, with their direction and reason |
| Around a holiday or storm | `get_metric_series` (by day), `list_context_events`, then `diagnose_entity` (week) | The daily counts and the dated events |

## 4. Tools

Every function in [tools.py](../src/chat/tools.py) whose name starts with `tool_` is a tool. Its name without the prefix, its docstring and its type hints form the definition that `beta_tool` sends to Claude. Each returns a JSON string.

| Group | Tool | Answers | Reads |
|---|---|---|---|
| Route | `load_skill(name)` | The workflow for the question | `skills/*.md` |
| Find | `find_entities(name_contains, entity_type, scope)` | A district or borough by name, neighbourhood or code; blocks by street or id | Place tree, blocks |
| | `locate_address(address)` | An address's block and district, and the sites on it with recent requests; the nearest listed house number if it isn't listed | Address directory, sites |
| | `find_metrics(text)` | A phrase mapped to a KPI or driver ("missed pickup", "snow") | Metric definitions and synonyms |
| Describe | `describe_schema()` | Levels, KPIs, drivers and roles, windows, outlook periods, accuracy on held-out blocks | Meta, conf |
| | `describe_metric(metric)` | A KPI's definition, coverage, known breaks and drivers by typical push; a driver's KPIs | Metric definitions, driver links |
| | `get_entity(entity_id)` | Where it sits and its typical conditions; for a block, its chance of each call type and its recent calls | Place tree, blocks, block scores |
| Measure | `get_metric_series(entity_id, metric, ...)` | A KPI or driver over time, optionally by descriptor | Daily and monthly observations, block counts, descriptors |
| | `compare_kpi(entity_id, kpi, period, end_date)` | A rolling week or month against the one before, and calls per 1,000 units | Daily observations, block counts |
| | `rank_entities_by_change(kpi, level, scope, period, by, order, n)` | Districts, boroughs, blocks or sites ranked by change, rate or count. Also a driver that varies by place, by its value: block traits from blocks up, refuse tonnage and permits from districts up (in total, per 1,000 homes or by change). Citywide drivers are refused, since every place has the same value | Same |
| | `list_requests(entity_id, kpi, ...)` | Request-level calls: descriptors, top sites, repeat share, a sample | Recent calls (28 days) |
| | `list_context_events(entity_id, ...)` | Holidays, ASP days, snow, heavy rain, heat, 311 data breaks | Context events |
| Explain and outlook | `diagnose_entity(entity_id, kpi, period, end_date)` | The change, the level against peers, and why: `change_explained` and `level_explained` | Counts, block scores, place explanations |
| | `get_forecast(entity_id, kpi, view)` | The next 28 days: a block's chance or a place's expected blocks, its likeliest blocks, why, and a plain count outlook for next week | Block and place scores, place explanations |
| | `list_drivers(kpi or driver, entity_id, period)` | What raises a KPI here, or where a driver raises calls most | Same |
| | `rank_blocks_by_chance(kpi, scope, n)` | The blocks most likely to get a call, and the blocks expected to get one | Block scores |
| Show | `show_visual(kind, ...)` | One chart or map under the answer, built from the data; the agent sees only a one-line summary (section 6) | Same as the tools it matches |

### Under the tools

```mermaid
flowchart TB
  TOOLS["tools.py<br/>17 tools: argument checks, names, JSON"] --> AN["analysis.py<br/>windows, changes, peers, rankings"]
  TOOLS --> MV["model_view.py<br/>chances, raising and lowering lists,<br/>place roll-ups, forecasts, driver links"]
  TOOLS --> NM["names.py<br/>ids to names and back"]
  AN --> ST["store.py<br/>counts and values by place and window"]
  MV --> ST
  ST --> GR["graph.py<br/>place tree, blocks, sites, metrics, links;<br/>load checks"]
  MV --> GR
  GR --> CF["conf.py<br/>kedro catalog and parameters"]
  CF --> FIN[("final_* tables<br/>loaded once at start")]
```

Everything is loaded into memory at start-up (about 0.95 GB), so a tool call is a lookup and takes milliseconds. Nothing calls the model or the pipeline at question time.

**Load checks.** On start-up `graph.py` checks the final layer and refuses to start if:
- a place has two parents, the place tree has a cycle or more than one root, or a block or site points at an unknown district or block;
- a final table is missing;
- a metric is measured on an unknown level or grain, or a ratio names a part that isn't a metric;
- a driver has no feature or no link to any KPI, or a component feeds no driver;
- a feature is mapped twice;
- the links disagree with the feature map.

### The tool contract

| Rule | How |
|---|---|
| Names only | Inputs go through `names.internal()` (a name, an id, or a KPI without `tgt_`), outputs through `names.display()`. The agent never sees `tgt_`, `ft_` or snake_case ids |
| One kind of place argument | `entity_id` and `scope` take a place id or alias ("BK04", "Bushwick", "BK 4"), a block id ("BK-03212", "Brooklyn block 3212") or a site id from `locate_address` |
| Errors are answers | A bad argument returns `{"error": ..., "closest": [...], "hint": ...}`, so the agent can retry with a valid name rather than fail |
| Tool bugs don't end the run | The `traced` wrapper in agent.py catches any exception and returns `{"error": "tool failed: ..."}`. The eval counts these as `tool_failures` |
| Windows are explicit | Every result states its window and the window it is compared with. Requests outside a level's coverage are clipped with a `note` (addresses: 28 days; block counts: 13 weeks) |
| Explanations come in two lists | `raising` and `lowering`, largest first, with only the contributions the business rules surface |
| Typical conditions carry no size | They come with the block's value and the median block in its district (or the citywide value for a place), never with chance points or expected blocks |

**An explanation item** (a block, from `diagnose_entity` or `get_forecast`):

| Field | Meaning |
|---|---|
| `factor`, `kind` | The readable factor name, and a condition in the period, a typical condition of the block, or the time of year |
| `chance_points` | How many percentage points it moves the block's chance (conditions in the period and the time of year) |
| `value`, `measured_as` | The factor's value and what that value is |
| `value_before`, `value_change` | In a change view: the value in the period before, and "higher than before (x against y)" |
| `typical_block_in_district` | For a typical condition: the median block in its district |
| `explains` | The short reason from `parameters_insights.yml` |

For a district, borough or the city the size is `expected_blocks` (blocks the factor adds or removes from the place's blocks expected to get a call) and `blocks_pushed`. A factor is listed only if it moves at least 0.5 expected blocks (`tools.min_expected_blocks`).

## 5. Holding the answer to the house style

The style rules sit in five places, and each one catches what the one before it misses:

```mermaid
flowchart LR
  R["System prompt rules"] --> S["Skill: answer shape<br/>and example"]
  S --> D["Draft"]
  D --> E["Style editor<br/>STYLE rules +<br/>tool results"]
  E --> F{"format_check"}
  F -- ok --> OUT["Answer"]
  F -- "too long, bullets,<br/>banned word, quotes" --> X["fit_format<br/>up to 2 repairs"]
  X --> OUT
```

| Layer | Where | Enforces |
|---|---|---|
| System prompt | `RULES` | Names in plain words, rolling windows only, the list matching the question's direction, "due to" for typical conditions, "chance" not risk, at most 3 sentences |
| Skill | `skills/*.md` | The answer shape for that kind of question, with an example |
| Style editor | `STYLE` | A second pass over every draft: one paragraph of at most 3 sentences; only the place asked about; no opposite-direction factors, earlier windows or runner-ups unless asked; numbers kept exactly as the tools give them; no new facts |
| Format check | `format_check` | Sentence count (not splitting on St., Ave., Mt., Dr., No.), one paragraph with no bullets, and `BANNED`: model, SHAP, predict, attribut, consistent with, typical volume, risk, and quotation marks |
| Repair | `fit_format` | Re-edits a failing answer, up to `answer_format.repair_attempts` (2) times |

The editor sees the tool results, so it can cut or reword a claim but has nothing to invent from. Keep `STYLE`, `BANNED`, the skills and the eval expectations in step when the style changes.

**Worked example** from the latest eval: "Why is illegal dumping so high in East New York compared with other Brooklyn districts?"

| Stage | What happened |
|---|---|
| Skill | `explain-drivers`, path 1 (why is it so high) |
| Tools | `load_skill` → `find_entities("East New York", District)` → `diagnose_entity(BK05, Illegal dumping, month)` |
| Draft (5 sentences) | East New York and Starrett City (Brooklyn 5) had 150 illegal dumping calls over the last four weeks. That is 1.96 per 1,000 residential units, the highest of Brooklyn's 18 districts, against a district median of 0.87. The tools give one reason for the high level. Its blocks have more vacant or industrial land, at 0.053 of tax lots against 0.04 citywide, and that kind of land attracts illegal dumping. No condition in the period is pushing the count up. Most of the calls are removal requests, at about 93%. |
| Final (3 sentences) | East New York and Starrett City (Brooklyn 5) had 150 illegal dumping calls over the last four weeks, which is 1.96 per 1,000 residential units, the highest of Brooklyn's 18 districts against a district median of 0.87. This higher level is due to the typical conditions of its blocks, which have more vacant or industrial land, at 0.053 of tax lots against 0.04 citywide, and that kind of land attracts illegal dumping. Most of the calls are removal requests, at about 93%. |
| Cost | 3 tool calls, 7.0 s, $0.060 |

The editor merged sentences, cut the talk about tools and the line about what isn't pushing, and turned the typical condition into "due to".

## 6. Charts and maps

Some answers come with one chart or map under Dumpy's bubble. The rules:
- **Built from data, never from the agent's numbers.** The agent only chooses a kind and its arguments. [visuals.py](../src/chat/visuals.py) builds the spec with the same functions the data tools use, so the chart shows the same numbers the answer quotes.
- **Rare.** At most one per answer, and only where a skill's **Visual:** line says. The server refuses a second visual, and any that would be too thin or too dense.
- **The text stands alone.** The CLI, the eval and the logs see the text, and the answer never mentions the chart (`RULES` and `STYLE`).

```mermaid
flowchart LR
  AG["Agent<br/>show_visual(kind, ids, kpi, ...)<br/>alongside the data tool"] --> V["visuals.py<br/>builds the spec from<br/>analysis, store, model_view"]
  V -- "spec" --> TR["traced (agent.py)<br/>keeps the spec on this<br/>question's trace"]
  TR -- "one-line summary" --> AG
  TR -- "visual event,<br/>after the answer" --> JS["static/visuals.js<br/>draws SVG under the bubble"]
  SH[("final_district_shapes<br/>/api/shapes, 61 KB")] --> JS
```

| Kind | Shows | Used for (skill path) | Limits |
|---|---|---|---|
| `trend` | A line per place: counts for one place, calls per 1,000 residential units for 2–3 places, labelled at the line ends | summarize-changes 4 (over the past year, since a date, week by week); explain-drivers around a holiday or storm; forecast-next-month 4 (weekly, last 13 weeks) | One KPI or driver, ≤3 places, ≤60 points. Day grain over 42 days becomes weeks. Partial periods are left out with a note |
| `reasons` | Bars of the conditions in the period and the time of year, from the list matching the question, in chance points (block) or expected blocks (place). A level view led by typical conditions becomes paired dots instead: the block against the median block in its district (a place against the city) | explain-drivers 0–3; forecast-next-month 2, 3 and 6 | ≥2 sized items for bars; typical conditions never get a size |
| `ranking` | The top 5 as bars (by a KPI, or by a driver's own value such as vacant land), the named one orange and the rest grey; when it ranks lower it takes 5th place with its rank. By change, a before-and-now dumbbell | locate (one KPI); summarize-changes 3; explain-drivers 1 when compared with peers, 4 within a district; forecast-next-month 1 in a borough or the city | ≥3 rows. Not for all six KPIs combined or addresses |
| `place_map` | The city's districts, zoomed to the place; its district is shaded and a block or address is a dot | drill-to-address; entity-lookup | Not for the whole city |
| `blocks_map` | One district with its top 5 blocks by chance (or calls) as numbered dots, listed below | forecast-next-month 1 in a district | One district, ≥3 blocks |
| `districts_map` | A borough's or the city's districts in 4 shades of blue (quartiles) by calls per 1,000 units or by the expected blocks a driver adds; the named or top one outlined in orange | explain-drivers 4 for a borough or the city | ≥3 districts with a value |

**No visual** for all six KPIs combined, descriptor splits, address rankings, compare_kpi alone, definitions and declined questions, or "what drives X in general".

**Drawing.** [static/visuals.js](../src/chat/web/static/visuals.js) draws plain SVG with no library. Blue `#0039a6` is the main series, orange `#ff6319` the place or block asked about, grey context. Charts are drawn at the card's real width and redrawn on resize, so text keeps its size on a phone. Hovering shows each value. Maps fetch the district outlines once from `/api/shapes` (PIN-gated, cached for a day), project them as flat metres, and zoom the view from the whole city to the place over 0.7 s, or jump there under reduced motion. Dots appear once it settles.

The page's block map is separate from the agent: `src/chat/map_view.py` serves it from the same final layer and functions, so a block's numbers on the map and in Dumpy's answers agree ([DEPLOY.md](DEPLOY.md), chat page reference).

## 7. Conversations, concurrency and logs

| Concern | How |
|---|---|
| History | Each turn sends the last 6 question-and-answer pairs (`web.history_turns`) as plain text messages. Tool calls and results aren't kept, so every turn looks its numbers up again |
| Conversations | Web: one thread per browser cookie, held in memory, cleared by Reset or a restart. CLI: `--chat` keeps history for the session |
| Concurrency | `make_tools(trace)` builds a fresh set of tools for each question, each writing to that question's own trace. The agent keeps no module-level mutable state, so several visitors can ask at once. Keep it that way |
| Question limit | 1,000 characters (`web.max_question_chars`) |
| Trace | Each tool call records `tool`, `input`, `output` and `ms` |
| Terminal tracing | `--trace` prints every call with the arguments the agent chose; outputs are cut at 1,500 characters on screen (`logs.terminal_tool_chars`) and kept whole in `logs/trace_<time>.txt` |

| Log | Written by | Holds |
|---|---|---|
| `logs/chat/<date>/<thread>-<turn>.json` | The web page, one per turn (and a `-reset` file on Reset) | Question, draft and final answer, skill, visual spec, tool calls (outputs up to 20,000 characters) with timings, tokens, cost, seconds, stop reason, data end |
| `logs/log_<time>.json` | `chat.run` (eval, `--ask`, `--chat`) | The same per question, plus the grade, and a `summary` for an eval. `provenance` hashes the system prompt, grader prompt, tool definitions, skills, conf, code and question set, so two runs can be compared |

On Fly both go to the Tigris bucket ([DEPLOY.md](DEPLOY.md)).

## 8. Evaluation

```mermaid
flowchart LR
  Y["eval/experiments.yaml<br/>q, skills, expect"] --> RUN["run_item<br/>ask(): the same path<br/>as the web page"]
  RUN --> G["grade_run<br/>Claude Opus 5.5"]
  G --> FC{"format_check"}
  FC -- "pass, but format fails" --> FAIL["fail: format"]
  FC -- else --> V["verdict"]
  RUN --> SK["skill_ok<br/>first skill in the expected list"]
  V & SK & FAIL --> LOG["logs/log_time.json<br/>results + summary"]
```

| Piece | Detail |
|---|---|
| Question set | [eval/experiments.yaml](../eval/experiments.yaml): one set of 28 questions across the seven skills, at place, block and address level, four of them trends over time and three driver rankings. Each has `q`, the acceptable first `skills`, the acceptable `visual` kinds (or `none`), and `expect`: what a correct answer says, with numbers worked out from the tools |
| Grader | [grader.py](../src/chat/grader.py). It sees the question, the expectation, the suggested skills, every tool call with its output (up to 20,000 characters each) and the final answer. It fails an answer that misses or contradicts the expected facts, states numbers the tools didn't give, uses model language or quotes, explains with factors pushing the other way, pads a why or worst answer, invents data or a measure, labels a status, or wrongly declines or answers |
| Grade | JSON: `verdict`, `answer_correct`, `grounded`, `tools_ok`, `failure_category`, `reason`. Categories: wrong_number, wrong_place, wrong_period_or_baseline, unsupported_claim, model_language, status_label, invented_measure, missed_refusal, false_refusal, incomplete, tool_error, wrong_driver |
| Checked in code | Skill routing (`skill_ok`), the visual shown (`visual_ok`), tool errors and failures, and the format check, which turns a pass into a fail |

### Latest full run

This run (2026-11-25) predates charts and maps and had 21 questions; the 28-question set with visual checks has not been run yet.

| Skill | Questions | Passed |
|---|---|---|
| summarize-changes | 1 | 1 |
| locate | 4 | 4 |
| explain-drivers | 6 | 3 |
| forecast-next-month | 5 | 3 |
| drill-to-address | 2 | 1 |
| entity-lookup | 1 | 1 |
| trust-and-lineage | 2 | 2 |
| **Total** | **21** | **15** |

| Measure | Result |
|---|---|
| Answers passed | 15 of 21 |
| Skill routed correctly | 20 of 21 |
| Tool calls per question | 2.9 on average (including `load_skill`); no tool errors in 60 calls |
| Time per question | 5.7 s median, 10.3 s at most |
| Cost | $1.28 for the agent and $0.36 for the grader: about $0.06 and $0.017 per question |
| Failures | wrong_driver 3, wrong_period_or_baseline 1, incomplete 1, unsupported_claim 1 |

All six misses were about the style, not the numbers. The style editor and one expectation were tightened after this run, and neither change has been re-run yet. Each question was run once (`n_repeats: 1`), and the grader hasn't been checked against human labels. The README and the portfolio quote these figures, so keep all three identical.

```bash
.venv/bin/python -m chat.run # full eval, 28 questions, ~$2.30
.venv/bin/python -m chat.run --only 4 7 # selected questions (1-based)
.venv/bin/python -m chat.run --ask "Which blocks in Bushwick are most likely to get dumping calls?" --trace # one ungraded question, with tool calls
.venv/bin/python -m chat.run --chat # multi-turn chat in the terminal
```

## 9. Changing the agent

**Add a tool:**
1. Write `tool_<name>` in [tools.py](../src/chat/tools.py) with type hints and a docstring that says what it returns and when to use it, with an `Args:` section. Return `_json(...)`, and `_error(...)` for bad input.
2. Resolve arguments with `_place` and `_kpi`, so it accepts the same names as every other tool.
3. Put lookups in `analysis.py`, `store.py` or `model_view.py`, not in the tool.
4. Add a line to `TOOL_STATUS` in [agent.py](../src/chat/agent.py) for the page, in Dumpy's voice but saying what the tool does.
5. Name it in the skills that should use it, and add an eval question.

**Add or change a visual:** add a builder to `BUILDERS` in [visuals.py](../src/chat/visuals.py) that returns a spec or raises `NotShown`, a `kind` in `tool_show_visual`, and a draw function in `DRAW` in `static/visuals.js`. Then name it in the skills' Visual lines and in the eval's `visual:` expectations. Check every refusal case by calling `tool_show_visual` directly.

**Add a skill:** add `src/chat/skills/<name>.md` with `name` and `description` front matter. The description is what routing reads, so give it the kinds of question in quotes. In the body, list the tools, give numbered paths by question, and end with the answer shape and an example. Add eval questions with `skills: [<name>]`.

**Change the answer style:** change `RULES` and `STYLE` (and `BANNED` if a word is now off limits) in agent.py, the skills that show the old wording, and the `expect` lines in the eval, together. Do not change `grader.py` or the grader model.

**Test without API cost:** tools are plain functions over data in memory. From `src/`, import one and call it at block, district, borough and city level:

```python
from chat.tools import tool_rank_blocks_by_chance, tool_diagnose_entity
print(tool_rank_blocks_by_chance("Illegal dumping", "BK04", 5))
print(tool_diagnose_entity("BK-03212", "Illegal dumping"))
```

Anything that calls the API (`chat.run`, the web page) costs money: the full eval is about $2.30.
