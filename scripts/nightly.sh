#!/bin/sh
# Nightly refresh on the trash-refresh machine, started at midnight New York time by .github/workflows/nightly-refresh.yml.
# Rebuilds the raw and intermediate layers, refits the block model on Mondays (or when there is none), validates it once when no
# validation exists, scores every block and publishes the final layer in Tigris (overwriting the last run), then restarts the chat.
set -eu
cd /app
# NYC publishes 311 data once a day (around 9:40 pm New York time), with that day only partly filled. So the last complete
# day is two days back in New York time: a run at midnight on the 25th uses data through the 23rd.
END=$(python -c "from datetime import datetime, timedelta; from zoneinfo import ZoneInfo; print((datetime.now(ZoneInfo('America/New_York')) - timedelta(days=2)).date())")
PARAMS="data_window.end=$END"

missing() {
  python - "$1" <<'PY'
import sys
from kedro.framework.session import KedroSession
from kedro.framework.startup import bootstrap_project
bootstrap_project(".")
with KedroSession.create(env="fly") as session:
    sys.exit(0 if not session.load_context().catalog.exists(sys.argv[1]) else 1)
PY
}

kedro run --env fly --pipelines raw,intermediate --params "$PARAMS"
if [ "$(date -u +%u)" = 1 ] || missing model; then
  kedro run --env fly --pipelines train --params "$PARAMS"
fi
if missing model_validation_summary; then
  kedro run --env fly --pipelines validate --params "$PARAMS"
fi
kedro run --env fly --pipelines score,final --params "$PARAMS"

# A failed reload is not fatal: the chat stops itself when idle and loads the new data on its next start.
curl -fsS --max-time 60 -X POST -H "Authorization: Bearer $CRON_TOKEN" "${CHAT_URL:-https://trash-chat.fly.dev}/api/admin/reload" \
  || echo "warning: chat reload failed; it will pick up the new data on its next start"
echo "refresh done: data_end=$END"
