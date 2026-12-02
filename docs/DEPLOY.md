# Deploying on Fly.io

This guide covers how project-trash runs in production: the nightly refresh, the chat page, and where the data lives. **Part 1** sets everything up once. **Part 2** covers the routine work: checking the nightly run, shipping code changes, and fixing the usual problems. Every command comes with what it does and why we use it.

The site is https://trash-chat.fly.dev. The block map is open to anyone; asking Dumpy needs the PIN.

## How it fits together

### Where everything runs

```mermaid
flowchart TB
  subgraph laptop["Your laptop"]
    CLI["fly CLI<br/>deploy, secrets, logs"]
    LOCAL["conf/local/<br/>tigris.env, cron.env"]
  end
  subgraph github["GitHub"]
    GHA["Actions cron<br/>05:00 UTC daily"]
  end
  subgraph fly["Fly.io, region ewr (New Jersey)"]
    REG["Image registry"]
    subgraph refresh["App: trash-refresh"]
      NIGHT["Machine nightly<br/>4 GB, runs then stops"]
    end
    subgraph chatapp["App: trash-chat"]
      CHAT["Machine<br/>2 GB, starts on a visit,<br/>stops after 10 idle min"]
    end
    TIG[("Tigris bucket trash-data<br/>data layers and logs")]
  end
  OD["NYC Open Data<br/>Open-Meteo"]
  USER["Visitor's browser"]
  ANT["Anthropic API"]

  CLI -->|fly deploy: build and push| REG
  REG --> NIGHT
  REG --> CHAT
  GHA -->|fly machine start| NIGHT
  OD --> NIGHT
  NIGHT -->|kedro reads and writes every layer| TIG
  NIGHT -->|POST /api/admin/reload| CHAT
  TIG -->|final layer, read at start| CHAT
  CHAT -->|turn logs, PIN attempts| TIG
  USER -->|HTTPS and PIN| CHAT
  CHAT <-->|agent calls| ANT
```

| Piece | Where | Machine | Runs |
|---|---|---|---|
| Chat page | Fly app `trash-chat` | shared-cpu-2x, 2 GB. Starts on the first visit, stops itself after 10 idle minutes | `python -m chat.web` |
| Nightly refresh | Fly app `trash-refresh` | performance-2x, 4 GB. Started at 05:00 UTC by GitHub Actions; stops when done | `scripts/nightly.sh` |
| Data and logs | Tigris bucket `trash-data` | none | `01_raw`, `02_intermediate`, `03_model`, `04_final`, `logs/chat/`, `logs/pin_attempts.json` |
| Scheduler | GitHub Actions | GitHub's runner, about 10 s a day | [.github/workflows/nightly-refresh.yml](../.github/workflows/nightly-refresh.yml) |

**Machine sizes:** measured with 2 threads, as on Fly. The chat peaks at about 0.95 GB after loading the final layer, on a 2 GB machine. The refresh peaks at about 2.4 GB while training on Mondays (1.9 GB otherwise), on a 4 GB machine.

| Stage | Time | Peak memory |
|---|---|---|
| `raw` | 9 min 41 s | 1.6 GB |
| `intermediate` | 50 s | 1.9 GB |
| `train` (Mondays, or when there is no model) | 8 min | 2.4 GB |
| `score` | 5 min 32 s | 0.9 GB |
| `final` | 10 s | 1.1 GB |
| `validate` (when there is no validation summary) | 9 min 43 s | 1.9 GB |

A night takes about 16 minutes, or 24 with training. On Fly, the first block run (all stages plus training and validation) took 34 minutes, 03:35 to 04:10 UTC, with `score` at 3 min 45 s.

**Data volumes:** raw 145 MB (50 MB of it the tax block outlines), intermediate 102 MB, model 100 MB, final 64 MB.

### What is inside the image

Both apps run the same Docker image ([Dockerfile](../Dockerfile)); only the command differs.

```mermaid
flowchart LR
  subgraph image["Docker image: python 3.12, CPU-only xgboost, src/, conf/base, conf/fly, scripts/"]
    direction LR
    subgraph refreshcode["Refresh: sh scripts/nightly.sh"]
      direction TB
      K["kedro run --env fly"] --> P1["pipelines/raw<br/>pull every source"]
      P1 --> P2["pipelines/intermediate<br/>blocks, graph tables,<br/>model inputs"]
      P2 --> P3["pipelines/model<br/>train (Mondays),<br/>score every block"]
      P3 --> P4["pipelines/final<br/>block and place scores,<br/>business rules"]
    end
    subgraph chatcode["Chat: python -m chat.web"]
      direction TB
      W["web/app.py<br/>PIN, streaming, logs"] --> AG["agent.py<br/>Claude tool runner,<br/>style editor"]
      AG --> T["tools.py, skills/"]
      T --> D["graph.py, store.py,<br/>analysis.py, model_view.py"]
      D --> C["conf.py<br/>kedro catalog"]
    end
    CONF["conf/base + conf/fly<br/>paths, parameters, rules"]
  end
  CONF -.-> K
  CONF -.-> C
  P4 -->|final tables| B[("bucket 04_final")]
  B --> C
```

The refresh writes the final tables, and the chat reads only those. Both read the same `conf/`. Setting `--env fly` (kedro) or `CONF_ENV=fly` (chat) swaps local `data/` paths for `s3://trash-data/...`.

### Configuration

All configuration is in `conf/`, read by both the refresh and the chat. `src/chat/conf.py` builds kedro's config loader with the same arguments as `src/insights/settings.py`, so the chat reads the catalog and parameters exactly as kedro does.

| File | Holds |
|---|---|
| `conf/base/globals.yml` | Where each layer and the logs live (local paths) |
| `conf/base/catalog.yml` | Every dataset, in flow order: raw, intermediate, model, final |
| `conf/base/parameters_insights.yml` | The refresh: data window and sources, places, blocks, calendar, metrics with readable names, model features and roles, `block_model`, `xgb`, `validation`, `driver_rules` |
| `conf/base/parameters_chat.yml` | The chat: agent and grader models, answer format, logs, tool defaults, peer levels, web page settings |
| `conf/fly/` | Fly overrides: every layer and the logs in the Tigris bucket, `xgb.nthread: 2` |
| `conf/local/` (gitignored) | Local secrets: keys file path, PIN, Tigris and cron credentials |

| Environment | Selected by | Data in |
|---|---|---|
| Local | Default | `data/01_raw` … `data/04_final`, `logs/` |
| Fly | `kedro run --env fly`, or `CONF_ENV=fly` for the chat | `s3://$BUCKET_NAME/...` |

`${env:NAME}` in conf reads an environment variable (a resolver in `src/insights/settings.py`), and environments merge softly over `base`, so an environment can override a single nested value.

**Pipeline commands:**

```bash
.venv/bin/kedro run # raw, intermediate, score, final (the default; needs a trained model)
.venv/bin/kedro run --pipelines train # retrain on the current inputs
.venv/bin/kedro run --pipelines validate # held-out-block validation after a model change
.venv/bin/kedro run --pipelines intermediate,score,final # rebuild without pulling
.venv/bin/kedro run --pipelines final # republish final tables and business rules only
sh scripts/nightly.sh # what the refresh machine runs, with the date window and the train and validate checks
```

### What happens each night

```mermaid
sequenceDiagram
  participant GH as GitHub Actions
  participant R as trash-refresh (nightly)
  participant B as Tigris bucket
  participant C as trash-chat
  GH->>R: fly machine start (05:00 UTC)
  R->>B: kedro pulls every source and rebuilds every layer
  R->>C: POST /api/admin/reload
  C-->>C: process exits, machine stops
  R-->>R: prints refresh done, machine stops
  Note over C: The next visit starts the chat,<br/>which loads the new final layer
```

1. `scripts/nightly.sh` runs kedro with `data_window.end` set to two days back in New York time, the last complete day: `raw` and `intermediate`, then `train` if it is Monday (UTC) or no model exists in the bucket, `validate` if no validation summary exists, then `score` and `final`.
   - NYC publishes 311 data once a day, around 9:40 pm New York time, and that day is only partly filled. On one check it held 4,022 calls against the usual 10,000 to 11,000.
   - So a run at midnight on the 25th uses data through the 23rd.
2. Every layer in the bucket is overwritten; no earlier version is kept.
3. If kedro succeeds, the script calls the chat's reload endpoint. The chat reads data only when it starts, so stopping it is how it picks up the new data.
4. If kedro fails, the reload is skipped and the chat keeps serving what it already loaded.

**What can go wrong:**
- **A failed run** can leave a mix of old and new files in the bucket, which the chat reads only if it starts before the next good run.
- **A visit in the last minute or so of a refresh** can start the chat on a mix of files; the reload at the end corrects it.

### Terms, for an ML reader

| Term | What it is | Closest ML analogy |
|---|---|---|
| Docker image | A frozen copy of the code, Python and libraries | A pinned environment plus the code, like a saved conda env |
| Registry | Where Fly stores images (`registry.fly.io/<app>`) | A model registry, for environments |
| App | A named group of machines with shared secrets and a URL | A project or workspace |
| Machine | A small VM that runs the image with one command, then runs, stops or sleeps | A training or inference job |
| `fly deploy` | Builds the image, pushes it, and restarts the app's machines on it | Re-launching a job on a new environment |
| Secret | An environment variable stored by Fly and injected into machines. "Staged" means saved but not yet applied; "Deployed" means machines have it | Credentials in a job's environment |
| Bucket (Tigris) | S3-compatible file storage outside the machines | An S3 data lake; the machines keep nothing |
| Health check | Fly calls `/healthz` to see if the chat is up | A liveness probe |
| Cron | A schedule written as `minute hour day month weekday`, in UTC; `0 5 * * *` is 05:00 daily | A scheduled pipeline trigger, as in Airflow |
| Token | A credential that lets one service act on another, such as GitHub starting a Fly machine | A service-account key |

### Secrets

| Secret | `trash-chat` | `trash-refresh` | GitHub | Where it comes from |
|---|---|---|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | yes | yes | | Printed once by `fly storage create`; saved in `conf/local/tigris.env` |
| `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `BUCKET_NAME` | yes | yes | | Same (`https://fly.storage.tigris.dev`, `auto`, `trash-data`) |
| `CRON_TOKEN` | yes | yes | | Generated once into `conf/local/cron.env`; the refresh sends it with the reload call |
| `ANTHROPIC_KEY` | yes | | | Your Claude API key |
| `CHAT_PIN` | yes | | | The PIN visitors type |
| `FLY_API_TOKEN` | | | yes | `fly tokens create deploy --app trash-refresh`; lets GitHub start the refresh machine and nothing else |

The Tigris variables have AWS-style names because Tigris speaks the S3 protocol; no AWS account is involved. Every command below reads secrets from a file or a hidden prompt, so no value is printed or left in your shell history. That's also why this guide avoids `fly secrets set NAME=value`.

## Part 1: Start-up

Do these once, in order, from the repo root. The chat won't start until the bucket holds data, so the first data load (step 5) comes before the first chat deploy (step 6).

### 0. Prerequisites

| Command | What it does | Why |
|---|---|---|
| `fly auth login` | Signs the fly CLI in to your account in a browser | Every `fly` command acts on your account. Fly needs a card on file to create machines |
| `fly tokens org <org-slug>` | Prints an org-wide token | Only if your org enforces SSO and blocks personal tokens; export it as `FLY_API_TOKEN` |

Don't use `fly launch`. It generates its own `fly.toml` and would drop the settings this setup relies on.

### 1. Create the chat app and the bucket

```bash
fly apps create trash-chat
fly storage create --app trash-chat --name trash-data
```

| Command | What it does | Why |
|---|---|---|
| `fly apps create trash-chat` | Registers the app name and its URL, `trash-chat.fly.dev`. No machine runs yet | Secrets and storage attach to an app, so it must exist first |
| `fly storage create ...` | Creates the Tigris bucket, prints its five credentials once, and stages them as secrets on `trash-chat` | The machines keep nothing between runs, so all data lives in the bucket |

### 2. Save the Tigris credentials

Paste the five printed lines into `conf/local/tigris.env`, one `KEY=value` per line with no quotes or `export`:
```
AWS_ACCESS_KEY_ID=tid_...
AWS_SECRET_ACCESS_KEY=tsec_...
AWS_ENDPOINT_URL_S3=https://fly.storage.tigris.dev
AWS_REGION=auto
BUCKET_NAME=trash-data
```
```bash
chmod 600 conf/local/tigris.env
(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; print(s3fs.S3FileSystem().ls(os.environ['BUCKET_NAME']))")
```

| Command | What it does | Why |
|---|---|---|
| `chmod 600 ...` | Makes the file readable only by you | It holds the keys to all the data |
| `(set -a; . ...; set +a; python ...)` | Loads the file as environment variables for that one command, then lists the bucket. It prints `[]` while the bucket is empty | Proves the keys work before anything depends on them |

Keep a copy in a password manager: Fly won't show these values again. `conf/local/` is ignored by git and Docker, so the file never leaves your laptop. If every copy is lost, create a new key pair in `fly storage dashboard trash-data`.

### 3. Stage the chat's other three secrets

```bash
python3 -c "import secrets; print('CRON_TOKEN=' + secrets.token_urlsafe(32))" > conf/local/cron.env
chmod 600 conf/local/cron.env
fly secrets import --stage --app trash-chat < conf/local/cron.env
grep '^ANTHROPIC_KEY=' /path/to/keys.md | fly secrets import --stage --app trash-chat
read -rs PIN && echo "CHAT_PIN=$PIN" | fly secrets import --stage --app trash-chat; unset PIN
fly secrets list --app trash-chat
```

| Command | What it does | Why |
|---|---|---|
| `python3 -c ... > cron.env` | Generates a random 32-byte token into a file | The refresh uses it to prove to the chat that the reload call is genuine. Otherwise anyone could restart the chat |
| `fly secrets import --stage ... < file` | Reads `KEY=value` lines from a file into the app's secrets; `--stage` saves them without restarting anything | The value never appears on screen. Staging lets you set everything before the first deploy |
| `grep '^ANTHROPIC_KEY=' ... \|` | Pipes just the API key line from your keys file into Fly | Same reason. Or type it at a hidden prompt, as with the PIN |
| `read -rs PIN && ...` | Asks for the PIN without echoing it, imports it, then forgets it | Keeps the PIN out of your shell history |
| `fly secrets list` | Shows names and fingerprints, never values | Check: eight names, all `Staged` |

### 4. Create the refresh app and give it its secrets

```bash
fly apps create trash-refresh
fly secrets import --app trash-refresh < conf/local/tigris.env
fly secrets import --app trash-refresh < conf/local/cron.env
fly secrets list --app trash-refresh
```

| Command | What it does | Why |
|---|---|---|
| `fly apps create trash-refresh` | A second app for the refresh | It needs a bigger machine than the chat, only runs for minutes a day, and needs fewer secrets: no Anthropic key, no PIN |
| `fly secrets import ...` (twice) | Gives it the bucket and the cron token | All it needs. Check: six names |

### 5. Build the image and load the first data

```bash
fly deploy --build-only --push --app trash-refresh --image-label latest
fly machine run registry.fly.io/trash-refresh:latest --app trash-refresh --region ewr \
  --vm-size performance-2x --vm-memory 4096 --rm --detach -- sh scripts/nightly.sh
fly logs --app trash-refresh
```

| Command | What it does | Why |
|---|---|---|
| `fly deploy --build-only --push ...` | Builds the Docker image on Fly's builder and stores it as `registry.fly.io/trash-refresh:latest`, without starting anything | The refresh runs as a one-off machine, not a web service, so we only need the image |
| `fly machine run ... --rm --detach -- sh scripts/nightly.sh` | Starts a 4 GB machine that runs the refresh once. `--rm` deletes the machine when it exits; `--detach` returns your prompt right away | Fills the empty bucket before the chat needs it |
| `fly logs --app trash-refresh` | Streams the machine's output | Watch for `refresh done: data_end=...`. A `warning: chat reload failed` line is expected this first time, because the chat isn't deployed yet |

If the launch fails with `MANIFEST_UNKNOWN` (404) right after the build, the new image hasn't reached every registry region yet. Wait a minute and run it again.

### 6. Deploy the chat

```bash
fly deploy --app trash-chat --ha=false
fly secrets list --app trash-chat
fly machine list --app trash-chat
```

| Command | What it does | Why |
|---|---|---|
| `fly deploy --app trash-chat --ha=false` | Builds the image from [fly.toml](../fly.toml) and the Dockerfile, creates the chat machine, and applies the staged secrets | `--ha=false` keeps one machine. Conversations and PIN attempt counts live in the machine's memory; with Fly's default of two, a visitor bouncing between them would lose earlier turns and get 6 PIN tries instead of 3 |
| `fly secrets list` | Shows the secrets | Check: every secret now `Deployed` |
| `fly machine list` | Shows the app's machines | Check: one machine. If there are two, run `fly scale count 1 --app trash-chat` |

Open https://trash-chat.fly.dev, check the map loads, then ask Dumpy a question and enter the PIN when the chat panel asks for it.

### 7. Create the nightly machine

```bash
sh scripts/deploy_refresh.sh
```

**What it does:** rebuilds the image and creates one stopped machine on `trash-refresh`, named `nightly`, set to run `scripts/nightly.sh` when started.

**Why:**
- **No Fly schedule:** Fly's own `--schedule daily` picks its own time of day, so the machine has none, and GitHub starts it instead.
- **Doesn't restart:** its restart policy is `no`, so it stops after one run instead of looping.
- **Replaces old machines:** if an older `nightly` has a Fly schedule, the script replaces it.

**Check:** `fly machine list --app trash-refresh` shows only `nightly`.

### 8. Start it at midnight from GitHub Actions

```bash
gh auth login
fly tokens create deploy --app trash-refresh | gh secret set FLY_API_TOKEN --repo ZacharyCosenza/project-trash
git push
```

| Command | What it does | Why |
|---|---|---|
| `gh auth login` | Signs the GitHub CLI in (once) | To set a repo secret from the terminal |
| `fly tokens create deploy --app trash-refresh \| gh secret set ...` | Creates a Fly token that can only manage `trash-refresh`, and pipes it straight into the repo secret `FLY_API_TOKEN` | GitHub needs permission to start the machine. Piping means the token is never shown, and the narrow scope limits the damage if it leaks |
| `git push` | Puts the workflow on the default branch | GitHub only runs scheduled workflows from there |

Instead of `gh`, you can run `fly tokens create deploy --app trash-refresh` on its own and paste the token at GitHub → the repo → Settings → Secrets and variables → Actions → New repository secret, named `FLY_API_TOKEN`.

**Test it:** GitHub → Actions → Nightly refresh → Run workflow, then watch `fly logs --app trash-refresh` for `refresh done`.

The workflow runs at 05:00 UTC: midnight in New York in winter, 1 am in summer, because GitHub's cron runs on UTC. GitHub can start scheduled jobs a few minutes late.

## Part 2: Maintenance

### Every morning: did the refresh run?

```bash
fly machine list --app trash-refresh
fly machine status <id> --app trash-refresh
fly logs --app trash-refresh --no-tail | grep -E "refresh done|warning|Error"
curl -s https://trash-chat.fly.dev/healthz
```

| Command | What it does | What to look for |
|---|---|---|
| `fly machine list` | Shows the `nightly` machine and its ID | The ID for the next command |
| `fly machine status <id>` | The machine's event log | A new `exit` event from last night with `exit_code=0`. `oom_killed=true` means it ran out of memory |
| `fly logs ... --no-tail \| grep ...` | Recent output, filtered | `refresh done: data_end=...` as the last line. Fly only keeps recent logs, so check the same day |
| `curl .../healthz` | Asks the chat what data it's serving (it wakes the chat if it's asleep) | `data_end` two days before the run date |

If nothing ran at all, see "The refresh didn't run" under Troubleshooting.

### After a code change

```bash
fly deploy --app trash-chat --ha=false
sh scripts/deploy_refresh.sh
sh scripts/deploy_refresh.sh --run
```

| Command | When | What it does | Why |
|---|---|---|---|
| `fly deploy --app trash-chat --ha=false` | You changed the chat: `src/chat/`, its conf, or the web page | Builds a new image and restarts the chat machine on it, checking `/healthz` | The running machine keeps its old image until a deploy |
| `sh scripts/deploy_refresh.sh` | You changed the pipeline: `src/insights/`, `parameters_insights.yml`, `scripts/` | Builds a new image and moves `nightly` onto it without running it. Retries if the registry hasn't caught up | The next midnight run uses the new code |
| `sh scripts/deploy_refresh.sh --run` | You want the change live now | Same, then starts a refresh | Rebuilds the data now instead of at midnight |

A change to what the pipeline publishes (a new column in a final table, a renamed driver in `conf/base/`) needs both. Deploy and run the refresh first, so the bucket has the new data, then deploy the chat.

The refresh needs this extra step because its machine runs our own image. project-recommendation's cron machine runs a fixed public curl image, so a plain deploy was enough there.

### After a change to the model's structure

`nightly.sh` retrains only on Mondays or when `03_model/model.pkl` is missing, and validates only when `03_model/validation_summary.json` is missing. After a change to the features, the target or the model's outputs, an old model in the bucket would be kept and `score` would fail on it. So tear the old model down first, run the refresh, and only then deploy the chat and remove what the old chat needed:

```bash
(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; fs = s3fs.S3FileSystem(); b = os.environ['BUCKET_NAME']; [fs.rm(p) for p in fs.find(b + '/03_model')]")
sh scripts/deploy_refresh.sh --run
fly logs --app trash-refresh
fly deploy --app trash-chat --ha=false
curl -s https://trash-chat.fly.dev/healthz
```

| Command | What it does | Why |
|---|---|---|
| `python -c "... fs.rm(...)"` | Deletes everything under `03_model/` in the bucket | So the next run trains and validates from scratch. The live chat reads only `04_final/`, so it keeps working |
| `sh scripts/deploy_refresh.sh --run` | Moves `nightly` onto the new image and starts it | This run trains and validates on top of the usual stages |
| `fly logs --app trash-refresh` | Follows the run | Wait for `refresh done`. The reload call can fail while the old chat can't read the new tables; that's fine |
| `fly deploy --app trash-chat --ha=false` | Deploys the matching chat | Only after the bucket holds the new final tables, or the chat refuses to start |
| `curl .../healthz` | Wakes the chat and shows its data window | Check it started on the new data |

Between the refresh finishing and the chat deploy, the old chat may fail to start if someone visits, so do the two back to back. Afterwards, delete final tables the new pipeline no longer writes; the old chat needed them until the new one was live.

**Done once on 2026-11-26** for the switch from the district model to the block model: removed `03_model/`, the district feature files in `02_intermediate/features/` and `01_raw/raw_311_history.parquet`; ran the refresh (34 minutes, `refresh done: data_end=2026-11-23`); deployed the chat; then removed `04_final/insights.parquet`. The bucket now holds only datasets in `conf/base/catalog.yml`, plus `logs/`.

To find leftovers after any change, list the bucket and compare it with the catalog's file paths; anything outside both and `logs/` is unused.

### Routine tasks

| Task | Command | What it does and why |
|---|---|---|
| Watch the chat live | `fly logs --app trash-chat` | One line per question with cost and seconds, plus any errors |
| Run the refresh now | GitHub → Actions → Nightly refresh → Run workflow, or `fly machine start <id> --app trash-refresh` | The same run as midnight, on demand, for example after fixing a failed night |
| Retrain or revalidate the model on the next run | Delete `03_model/model.pkl` (retrain) or `03_model/validation_summary.json` (revalidate) in the bucket: `(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; s3fs.S3FileSystem().rm(os.environ['BUCKET_NAME'] + '/03_model/model.pkl')")`, then run the refresh | `nightly.sh` trains and validates when these are missing. Revalidate after any model or feature change, so the accuracy the chat quotes is current |
| Pause the refresh | GitHub → Actions → Nightly refresh → ⋯ → Disable workflow | Stops the nightly runs; the data stays as it is |
| Pause the chat | `fly scale count 0 --app trash-chat`; `fly scale count 1 --app trash-chat` to resume | Takes the page offline and stops all spending on it |
| Change the PIN | `read -rs PIN && echo "CHAT_PIN=$PIN" \| fly secrets import --app trash-chat; unset PIN` | Without `--stage` it applies at once and restarts the chat. The cookie key comes from the PIN, so everyone has to enter the new one |
| Replace the Anthropic key | `grep '^ANTHROPIC_KEY=' /path/to/keys.md \| fly secrets import --app trash-chat` | Same pattern; restarts the chat |
| Replace the cron token | Regenerate `conf/local/cron.env` as in step 3, then `fly secrets import` it to both apps | Both apps must hold the same value, or the nightly reload is refused |
| Replace the Fly token in GitHub | Repeat the step 8 pipe; `fly tokens list --app trash-refresh` and `fly tokens revoke <id>` remove the old one | If it leaked or expired |
| Read chat logs | `(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; print(s3fs.S3FileSystem().ls(os.environ['BUCKET_NAME'] + '/logs/chat'))")`, or `fly storage dashboard trash-data` | One JSON file per turn under `logs/chat/<date>/`: question, answer, tool calls, tokens, cost |
| Lift a PIN lockout early | Delete `logs/pin_attempts.json` in the bucket, then `fly machine restart <id> --app trash-chat` | Lockouts last 24 hours and survive restarts, because they're stored in the bucket |
| Run the page locally | `PORT=8091 .venv/bin/python -m chat.web` | Reads local `data/` and the PIN from `conf/local/parameters_local.yml`. Port 8080 may be taken by other tools |
| Point a local run at the bucket | `set -a; . conf/local/tigris.env; set +a`, then `kedro run --env fly`, or `CONF_ENV=fly` for the chat | Debug against production data from your laptop |

### Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `MANIFEST_UNKNOWN` (404) when creating or updating a machine | The just-pushed image hasn't reached every registry region | Wait a minute and retry; `deploy_refresh.sh` retries on its own |
| A `fly machine run` command never returns | It waits for the machine to finish | Add `--detach` and follow `fly logs` instead |
| The refresh didn't run | The workflow is paused (GitHub pauses scheduled workflows after 60 days with no commits), the `FLY_API_TOKEN` secret is missing or expired, or `nightly` was deleted | Check GitHub → Actions for the run and its error; re-enable the workflow, repeat step 8, or run `sh scripts/deploy_refresh.sh` |
| The refresh ran but `exit_code` isn't 0 | A source was down, or the pipeline hit an error | Read `fly logs --app trash-refresh`, fix, then run it again. The chat keeps serving the previous data meanwhile |
| `oom_killed=true` | The refresh needed more than 4 GB | Raise `--vm-memory` in `deploy_refresh.sh` and run it |
| The page doesn't load | The chat crashed on start, often because the final layer is missing or half-written | `fly logs --app trash-chat`; run the refresh, and the next visit restarts the chat |
| `data_end` is old | The last refresh failed, or the chat hasn't restarted since | Check the refresh first; `fly machine restart <id> --app trash-chat` reloads the data |
| Two chat machines in `fly machine list` | A deploy without `--ha=false` | `fly scale count 1 --app trash-chat` |
| "Too many wrong attempts" for someone who knows the PIN | 3 wrong tries from their IP in 24 hours | Lift the lockout (Routine tasks) |

### Monthly cost (approximate)

| Item | Cost |
|---|---|
| `trash-chat` | Billed only while running: about $0.016 per hour on shared-cpu-2x with 2 GB |
| `trash-refresh` | About $0.09 per hour on performance-2x with 4 GB; a nightly run under 30 minutes is about $1–2 a month |
| Tigris | About 1 GB stored; the first 5 GB is free |
| GitHub Actions | Free: about 10 seconds a day |
| Claude API | About $0.05–0.08 per question. There is no spending cap beyond the PIN |

## Reference: the chat page

| Feature | Detail |
|---|---|
| PIN | Only the chat needs it: `/api/chat` and `/api/reset` refuse without the cookie, and the chat panel shows a PIN form before the first question. `/api/unlock` compares the PIN in constant time and sets a 30-day `httponly` cookie, signed with a key derived from the PIN. The map, its data and `/api/shapes` are public |
| Attempt limit | 3 wrong PINs from one IP lock it out for 24 hours (`web.pin_max_attempts`, `web.pin_lockout_hours`). The counts sit in `logs/pin_attempts.json` as hashed IPs, and a correct PIN clears them. Someone with many IP addresses still gets 3 tries per address |
| Conversations | Each browser gets a thread cookie. The last 6 turns are kept in memory; Reset starts a new thread, and a restart clears every thread |
| Concurrency | Several visitors can chat at once; two questions sent together finished in about 8 s each |
| Idle stop | The app exits after 10 minutes with no requests or open streams, and Fly starts it on the next visit (`auto_start_machines` in `fly.toml`) |
| Block map | The page opens on a map of every tax block (MapLibre GL 4.7.1, saved in `static/vendor/` with its licence; no basemap or tiles, so no outside service), coloured by the KPI or feature chosen in the header (KPIs as calls in the last 4 weeks, their 4-week change, or the 28-day chance of a call; features only if they vary by place, since citywide weather and calendar features would colour every block the same), with the data's end date and refresh time. Clicking a block opens its card. Settings are in `parameters_chat.yml` (`chat.map`). Public endpoints: `GET /api/map/layers`, `/api/map/shapes?v=<version>` (cached a day per version), `/api/map/values?layer=&mode=` and `/api/map/block/<id>?layer=&mode=`. The chat refuses to start without `final_block_shapes`, so run the refresh before the first chat deploy that needs it |
| Caching | The pages link every script and stylesheet as `/static/<file>?v=<hash of the static files>`, cached for a year; the pages themselves and unversioned files are re-checked on every visit (`Cache-Control: no-cache`). So a deploy can never leave a browser with the new page and old styles. Link any new static file the same way: as `src="/static/..."` or `href="/static/..."` in `index.html` |
| Dumpy panel | The chat sits on the right, headed "Ask Dumpy!"; on a phone it is a sheet opened by the "Ask Dumpy!" button. A block card's "Ask Dumpy about this block" fills in the question |
| Charts and maps | At most one per answer, in a card under the bubble, drawn by `static/visuals.js` from a spec the server builds ([AGENTIC.md](AGENTIC.md) section 6). Maps fetch the district outlines once from `GET /api/shapes`, which needs the PIN cookie and is cached for a day. The chat refuses to start if `final_district_shapes` is missing, so a refresh that publishes it must run before a chat deploy that needs it |
| Mascot | Dumpy answers from a speech bubble and wiggles while he works, with NYC status lines. His image is `src/chat/web/static/dumpy.png`, a transparent, resized copy of `docs/images/dumpy.png`, because `docs/` isn't copied into the image |
