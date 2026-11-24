#!/bin/sh
# Nightly refresh on the trash-refresh machine, started at midnight New York time by .github/workflows/nightly-refresh.yml.
# Rebuilds every layer in Tigris (overwriting the last run), then restarts the chat.
set -eu
cd /app
# NYC publishes 311 data once a day (around 9:40 pm New York time), with that day only partly filled. So the last complete
# day is two days back in New York time: a run at midnight on the 25th uses data through the 23rd.
END=$(python -c "from datetime import datetime, timedelta; from zoneinfo import ZoneInfo; print((datetime.now(ZoneInfo('America/New_York')) - timedelta(days=2)).date())")

kedro run --env fly --params "data_window.end=$END"

# A failed reload is not fatal: the chat stops itself when idle and loads the new data on its next start.
curl -fsS --max-time 60 -X POST -H "Authorization: Bearer $CRON_TOKEN" "${CHAT_URL:-https://trash-chat.fly.dev}/api/admin/reload" \
  || echo "warning: chat reload failed; it will pick up the new data on its next start"
echo "refresh done: data_end=$END"
