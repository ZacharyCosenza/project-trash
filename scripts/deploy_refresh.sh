#!/bin/sh
# Build and push the refresh image, then point trash-refresh's scheduled machine ("nightly") at it, creating the machine
# the first time. Run from the repo root after any code change:  sh scripts/deploy_refresh.sh [--run]
# --run also starts a refresh now instead of waiting for the schedule.
set -eu
APP=trash-refresh
NAME=nightly
IMAGE=registry.fly.io/$APP:latest

fly deploy --build-only --push --app "$APP" --image-label latest

ID=$(fly machine list --app "$APP" --json | python3 -c "import sys, json; print(next((m['id'] for m in json.load(sys.stdin) if m.get('name') == '$NAME'), ''))")

# A just-pushed image can take a minute to reach every registry region (MANIFEST_UNKNOWN), so retry a few times.
for attempt in 1 2 3 4 5; do
    if [ -z "$ID" ]; then
        fly machine run "$IMAGE" --app "$APP" --name "$NAME" --region ewr --vm-size performance-2x --vm-memory 4096 \
            --schedule daily --detach -- sh scripts/nightly.sh && break
    else
        fly machine update "$ID" --app "$APP" --image "$IMAGE" --skip-start --yes && break
    fi
    [ "$attempt" = 5 ] && exit 1
    echo "retrying in 30s (attempt $attempt failed)"
    sleep 30
done

ID=$(fly machine list --app "$APP" --json | python3 -c "import sys, json; print(next(m['id'] for m in json.load(sys.stdin) if m.get('name') == '$NAME'))")
echo "scheduled machine $NAME ($ID) is on the new image"
if [ "${1:-}" = "--run" ]; then
    fly machine start "$ID" --app "$APP"
    echo "refresh started: fly logs --app $APP"
fi
