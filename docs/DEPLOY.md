# Deploying on Fly.io

Two Fly apps share one Docker image and one Tigris bucket.

| Piece | Fly app | Machine | Runs |
|---|---|---|---|
| Chat page | `trash-chat` | shared-cpu-2x, 2 GB, `ewr`. Starts on the first visit and stops itself after 10 idle minutes | `python -m chat.web` |
| Nightly refresh | `trash-refresh` | performance-2x, 4 GB, `ewr`; started at 05:00 UTC (midnight in New York in winter) by a GitHub Actions cron | `scripts/nightly.sh` |
| Data and logs | Tigris bucket | none | `01_raw`, `02_intermediate`, `03_model`, `04_final`, `logs/chat/`, `logs/pin_attempts.json` |

Memory was measured locally:
- **Chat service:** about 1.0 GB peak after loading the final layer.
- **Refresh:** about 2.0 GB peak across intermediate, model and final.

Each machine is sized at twice its measured peak.

**Data volumes:** raw 43 MB, intermediate 22 MB, model 15 MB, final 27 MB. Each refresh overwrites them in place.

## How a refresh goes live

1. `scripts/nightly.sh` runs `kedro run --env fly` with `data_window.end` set to two days back in New York time, the last complete day. NYC publishes 311 data once a day, around 9:40 pm New York time, and that day is only partly filled; on one check it held 4,022 calls against the usual 10,000 to 11,000. So a run at midnight on the 25th uses data through the 23rd.
2. Every layer is read from and written to the bucket (`conf/fly/globals.yml`), replacing the previous night's files. No earlier version is kept.
3. If the run succeeds, the script calls `POST /api/admin/reload` on the chat. That stops the chat process, and the next visit starts it on the new data.
4. The chat reads the final layer only when it starts. A run that fails leaves the chat running on what it already loaded.

**What can go wrong:**
- **A failed run** can leave a mix of old and new files in the bucket. The chat picks up that mix only if it starts before the next good run.
- **A visit during the final stage**, about a minute at the end of the refresh, can start the chat on a mix of files. The reload at the end corrects it.

## Secrets

Eight secrets go on the chat app and six on the refresh app. None is in the repo. The two credential files stay in `conf/local/`, which git and Docker both ignore.

| Secret | `trash-chat` | `trash-refresh` | Where it comes from |
|---|---|---|---|
| `AWS_ACCESS_KEY_ID` | yes | yes | Printed once by `fly storage create`, then saved to `conf/local/tigris.env` |
| `AWS_SECRET_ACCESS_KEY` | yes | yes | Same |
| `AWS_ENDPOINT_URL_S3` | yes | yes | Same (`https://fly.storage.tigris.dev`) |
| `AWS_REGION` | yes | yes | Same (`auto`) |
| `BUCKET_NAME` | yes | yes | Same (`trash-data`) |
| `CRON_TOKEN` | yes | yes | Generated once into `conf/local/cron.env`; the refresh app sends it to `/api/admin/reload` |
| `ANTHROPIC_KEY` | yes | no | Your Claude API key (the keys file named by `chat_local.keys_file` in `conf/local/parameters_local.yml`) |
| `CHAT_PIN` | yes | no | The PIN visitors type |

The five Tigris names are AWS-style because Tigris speaks the S3 protocol; no AWS account is involved.

All the commands below read secrets from a file or a hidden prompt, so no secret is printed or left in your shell history. Avoid `fly secrets set NAME=value`, which leaves the value in your history.

## Prerequisites

- `fly auth login`, with a card on the account.
- If your org enforces SSO, mint an org token (`fly tokens org <org-slug>`) and export it as `FLY_API_TOKEN`, as in project-recommendation's `docs/PRODUCTION.md`.

## First deploy

Don't use `fly launch`: it rewrites `fly.toml`. Run everything from the repo root.

The chat won't start until the bucket holds data, so the first data load comes before the first chat deploy.

### 1. Create the chat app and the bucket
```bash
fly apps create trash-chat
fly storage create --app trash-chat --name trash-data
```
`fly storage create` prints the five Tigris variables once, as `KEY=value` lines, and stages them as secrets on `trash-chat`.

### 2. Save the Tigris variables
Paste the five printed lines into `conf/local/tigris.env`. It should look like this:
```
AWS_ACCESS_KEY_ID=tid_...
AWS_SECRET_ACCESS_KEY=tsec_...
AWS_ENDPOINT_URL_S3=https://fly.storage.tigris.dev
AWS_REGION=auto
BUCKET_NAME=trash-data
```
Use one `KEY=value` per line, with no quotes, spaces or `export`. Then make the file readable only by you:
```bash
chmod 600 conf/local/tigris.env
```
Check that the keys reach the bucket. This should print `[]` while the bucket is empty:
```bash
(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; print(s3fs.S3FileSystem().ls(os.environ['BUCKET_NAME']))")
```
Also keep a copy in a password manager, because Fly won't show these values again. If every copy is lost, create a new key pair in `fly storage dashboard trash-data` and import it to both apps again.

### 3. Stage the chat's other three secrets
`fly storage create` already staged the five Tigris secrets.

**Cron token.** Generate it once and keep it beside the Tigris file; the refresh app needs the same value:
```bash
python3 -c "import secrets; print('CRON_TOKEN=' + secrets.token_urlsafe(32))" > conf/local/cron.env
chmod 600 conf/local/cron.env
fly secrets import --stage --app trash-chat < conf/local/cron.env
```

**Anthropic key.** Take it straight from your keys file, which holds a line `ANTHROPIC_KEY=sk-ant-...`:
```bash
grep '^ANTHROPIC_KEY=' /path/to/keys.md | fly secrets import --stage --app trash-chat
```
Or type it at a hidden prompt:
```bash
read -rs KEY && echo "ANTHROPIC_KEY=$KEY" | fly secrets import --stage --app trash-chat; unset KEY
```

**PIN.** Type it at a hidden prompt:
```bash
read -rs PIN && echo "CHAT_PIN=$PIN" | fly secrets import --stage --app trash-chat; unset PIN
```

**Check.** You should see eight names, all `Staged`:
```bash
fly secrets list --app trash-chat
```

`AWS_ACCESS_KEY_ID`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `AWS_SECRET_ACCESS_KEY`, `ANTHROPIC_KEY`, `BUCKET_NAME`, `CHAT_PIN`, `CRON_TOKEN`. They stay staged until the deploy in step 6.

### 4. Create the refresh app and give it its secrets
The refresh needs only the bucket and the cron token:
```bash
fly apps create trash-refresh
fly secrets import --app trash-refresh < conf/local/tigris.env
fly secrets import --app trash-refresh < conf/local/cron.env
fly secrets list --app trash-refresh
```
The last command should show six names: the five Tigris ones and `CRON_TOKEN`.

### 5. Build the image and load the first data
```bash
fly deploy --build-only --push --app trash-refresh --image-label latest
```
First, check that a refresh machine receives its secrets. This prints only a count, which should be 6, and the machine deletes itself:
```bash
fly machine run registry.fly.io/trash-refresh:latest --app trash-refresh --region ewr --rm --detach \
  -- sh -c 'env | grep -cE "^(AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_ENDPOINT_URL_S3|AWS_REGION|BUCKET_NAME|CRON_TOKEN)="'
fly logs --app trash-refresh --no-tail | tail -8
```
- **If it prints less than 6**, run `fly secrets deploy --app trash-refresh` and check again.
- **If the launch fails with `MANIFEST_UNKNOWN` (404)** right after the build, the pushed image hasn't reached every registry region yet. Wait a minute and retry.

Then start the real run. `--detach` returns you to the prompt while the machine works:
```bash
fly machine run registry.fly.io/trash-refresh:latest --app trash-refresh --region ewr \
  --vm-size performance-2x --vm-memory 4096 --rm --detach -- sh scripts/nightly.sh
fly logs --app trash-refresh
```
The run pulls every source, builds every layer and trains the model. Watch for `refresh done`.

Before that, a `warning: chat reload failed` line is expected the first time, because the chat isn't deployed yet. Check that the bucket now holds `01_raw`, `02_intermediate`, `03_model` and `04_final`:
```bash
(set -a; . conf/local/tigris.env; set +a; .venv/bin/python -c "import os, s3fs; print(s3fs.S3FileSystem().ls(os.environ['BUCKET_NAME']))")
```

### 6. Deploy the chat
This also applies the eight staged secrets:
```bash
fly deploy --app trash-chat --ha=false
fly secrets list --app trash-chat
fly machine list --app trash-chat
```
- **`--ha=false`** keeps the chat to one machine; by default the first deploy creates two. Conversations and PIN attempt counts live in the machine's memory, so with two machines a visitor bouncing between them would lose earlier turns, and the 3-attempt limit would become 6. Later deploys keep the machine count.
- **`fly secrets list`** should now show every secret as `Deployed`.
- **`fly machine list`** should show one machine. If it shows two, run `fly scale count 1 --app trash-chat`.

Then open https://trash-chat.fly.dev, enter the PIN and ask a question.

### 7. Create the nightly machine
```bash
sh scripts/deploy_refresh.sh
```
This builds the image and creates one machine on `trash-refresh`, named `nightly`, that runs `scripts/nightly.sh` when started. It has no Fly schedule, because Fly's `--schedule daily` picks its own time of day. If an older `nightly` machine has a Fly schedule, the script replaces it. `fly machine list --app trash-refresh` should show only `nightly`.

### 8. Start it at midnight from GitHub Actions
[.github/workflows/nightly-refresh.yml](../.github/workflows/nightly-refresh.yml) starts `nightly` at 05:00 UTC every day: midnight in New York in winter, 1 am in summer, since GitHub's cron runs on UTC.

It needs a Fly token that can only manage `trash-refresh`, stored as the repo secret `FLY_API_TOKEN`. Either pipe it straight into GitHub, so it is never printed:
```bash
gh auth login # once
fly tokens create deploy --app trash-refresh | gh secret set FLY_API_TOKEN --repo ZacharyCosenza/project-trash
```
Or run `fly tokens create deploy --app trash-refresh` and paste the token at GitHub → the repo → Settings → Secrets and variables → Actions → New repository secret, named `FLY_API_TOKEN`.

Then push the workflow to the default branch; GitHub only runs scheduled workflows from there. To test it, open Actions → Nightly refresh → Run workflow and watch `fly logs --app trash-refresh`.

GitHub can start scheduled jobs a few minutes late. It also pauses them after 60 days without a commit to the repo, and re-enabling them is one click under Actions.

## After a code change

```bash
fly deploy --app trash-chat --ha=false # chat
sh scripts/deploy_refresh.sh # refresh: rebuild the image and move the nightly machine onto it
sh scripts/deploy_refresh.sh --run # same, and start a refresh now
```

Here the refresh machine runs our own image. That differs from project-recommendation, whose cron machine runs a fixed public curl image. So after a pipeline change, the machine has to be moved onto the new image, and `deploy_refresh.sh` does that: it finds the `nightly` machine by name and updates it without starting a run. It also retries for a couple of minutes if the just-pushed image hasn't reached every registry region yet (`MANIFEST_UNKNOWN`).

## Operations

| Task | Command |
|---|---|
| Live logs (one summary line per chat turn) | `fly logs --app trash-chat` |
| Change the PIN (signs out every browser) | `read -rs PIN && echo "CHAT_PIN=$PIN" \| fly secrets import --app trash-chat; unset PIN` |
| Pause the chat | `fly scale count 0 --app trash-chat` (`fly scale count 1` to resume) |
| Run the refresh now, without rebuilding | GitHub → Actions → Nightly refresh → Run workflow; or `fly machine start <id> --app trash-refresh`, with the ID from `fly machine list --app trash-refresh` |
| Pause the refresh | GitHub → Actions → Nightly refresh → ⋯ → Disable workflow |
| Check last night's refresh | `fly machine status <id> --app trash-refresh` (a new `exit` event with `exit_code=0`); `fly logs --app trash-refresh --no-tail \| grep "refresh done"`; `curl -s https://trash-chat.fly.dev/healthz` (`data_end` is two days before the run) |
| Read chat logs | Each turn is `logs/chat/<date>/<thread>-<turn>.json` in the bucket, and a reset adds a `-reset.json` record. List them with `aws s3 ls s3://$BUCKET_NAME/logs/chat/ --endpoint-url https://fly.storage.tigris.dev`, or in the Tigris console (`fly storage dashboard trash-data`) |

## The chat page

- **PIN:** `/api/unlock` compares the PIN in constant time and sets a 30-day `httponly` cookie, signed with a key derived from the PIN.
- **Attempt limit:** 3 wrong PINs from one IP lock that IP out for 24 hours (`web.pin_max_attempts`, `web.pin_lockout_hours`). Even the right PIN is then refused.
  - The counts are kept in `logs/pin_attempts.json` in the bucket, so a restart doesn't reset them. The file holds hashed IPs, not raw ones.
  - A correct PIN clears that IP's count.
  - To lift a lockout early, delete the file and restart the chat (`fly machine restart <id> --app trash-chat`).
  - Someone with many IP addresses still gets 3 tries per address.
- **One machine:** the chat runs on a single machine, because conversations and PIN attempt counts live in its memory.
- **Conversations:** each browser gets a thread cookie. The last 6 turns are kept in memory as context. Reset starts a new thread; a restart clears every thread.
- **Concurrency:** several visitors can chat at once, each question with its own tool trace. Two questions sent together finished in about 8 s each, the same as one alone.
- **Spend:** about $0.08 per question. There is no cap beyond the PIN.

## Running the page locally

Put the PIN in `conf/local/parameters_local.yml` (gitignored):
```yaml
chat_local:
  keys_file: /path/to/keys.md
  pin: "6163"
```
Then start the page:
```bash
.venv/bin/python -m chat.web
PORT=8091 .venv/bin/python -m chat.web
```
The first command listens on http://127.0.0.1:8080. The second uses another port if 8080 is taken. Turn logs go to `logs/chat/`.

To point a local run at the bucket, load the Tigris variables with `set -a; . conf/local/tigris.env; set +a`, then pass `--env fly` to kedro, or set `CONF_ENV=fly` for the chat.

## Monthly cost (approximate)

| Item | Cost |
|---|---|
| `trash-chat` | Billed only while running: about $0.016 per hour on shared-cpu-2x with 2 GB |
| `trash-refresh` | About $0.09 per hour on performance-2x with 4 GB; a nightly run of under 30 minutes is about $1–2 a month |
| Tigris | About 1 GB stored; the first 5 GB is free |
| Claude API | About $0.08 per question |
