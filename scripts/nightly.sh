#!/bin/sh
# Nightly refresh on the trash-refresh machine: rebuild every layer in Tigris (overwriting the last run), then restart the chat.
set -eu
cd /app
END=$(date -u -d yesterday +%F)

kedro run --env fly --params "data_window.end=$END"

# A failed reload is not fatal: the chat stops itself when idle and loads the new data on its next start.
curl -fsS --max-time 60 -X POST -H "Authorization: Bearer $CRON_TOKEN" "${CHAT_URL:-https://trash-chat.fly.dev}/api/admin/reload" \
  || echo "warning: chat reload failed; it will pick up the new data on its next start"
echo "refresh done: data_end=$END"
