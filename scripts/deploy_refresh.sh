#!/bin/sh
# Build and push the refresh image, then point trash-refresh's machine ("nightly") at it, creating the machine the first time.
# The machine has no Fly schedule: GitHub Actions starts it at midnight (.github/workflows/nightly-refresh.yml).
# Run from the repo root after any code change:  sh scripts/deploy_refresh.sh [--run]
# --run also starts a refresh now.
set -eu
APP=trash-refresh
NAME=nightly
IMAGE=registry.fly.io/$APP:latest

machine() {
    fly machine list --app "$APP" --json | python3 -c "import sys, json; m = next((m for m in json.load(sys.stdin) if m.get('name') == '$NAME'), None); print(m and m['id'] or '', m and (m.get('config') or {}).get('schedule') or '')"
}

fly deploy --build-only --push --app "$APP" --image-label latest

set -- "${1:-}" $(machine)
RUN=$1 ID=${2:-} SCHEDULE=${3:-}
if [ -n "$ID" ] && [ -n "$SCHEDULE" ]; then
    echo "removing the old Fly-scheduled machine $ID ($SCHEDULE); GitHub Actions starts the refresh now"
    fly machine destroy "$ID" --app "$APP" --force
    ID=
fi

# A just-pushed image can take a minute to reach every registry region (MANIFEST_UNKNOWN), so retry a few times.
for attempt in 1 2 3 4 5; do
    if [ -z "$ID" ]; then
        fly machine create "$IMAGE" --app "$APP" --name "$NAME" --region ewr --vm-size performance-2x --vm-memory 4096 \
            --restart no -- sh scripts/nightly.sh && break
    else
        fly machine update "$ID" --app "$APP" --image "$IMAGE" --skip-start --yes && break
    fi
    [ "$attempt" = 5 ] && exit 1
    echo "retrying in 30s (attempt $attempt failed)"
    sleep 30
done

ID=$(machine | cut -d' ' -f1)
echo "machine $NAME ($ID) is on the new image"
if [ "$RUN" = "--run" ]; then
    fly machine start "$ID" --app "$APP"
    echo "refresh started: fly logs --app $APP"
fi
