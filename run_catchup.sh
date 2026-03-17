#!/bin/bash
# run_catchup.sh — Boot-time catch-up runner.
#
# Called at @reboot (after a 90s delay to let network come up).
# On weekdays: if the pipeline hasn't run today yet AND it's between
#              9 AM and 6 PM, run the full pipeline immediately.
#              The scheduled 12/3/6 PM cron jobs fire normally after that.
# On weekends: nothing — the 6 PM cron handles it.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SENTINEL="$SCRIPT_DIR/logs/.last_run_date"
TODAY="$(date +%Y-%m-%d)"
DOW="$(date +%u)"   # 1=Mon … 5=Fri, 6=Sat, 7=Sun
HOUR="$(date +%-H)" # 0–23, no leading zero

echo "=== Catch-up check at $(date '+%Y-%m-%d %H:%M:%S') (DOW=$DOW HOUR=$HOUR) ==="

# Weekends only have a single 6 PM cron — nothing to catch up
if [ "$DOW" -ge 6 ]; then
    echo "Weekend — catch-up not needed (6 PM cron will handle it)"
    exit 0
fi

# Only relevant during running hours
if [ "$HOUR" -lt 9 ] || [ "$HOUR" -ge 18 ]; then
    echo "Outside running hours (9 AM – 6 PM) — skipping"
    exit 0
fi

# Check sentinel: already ran today?
if [ -f "$SENTINEL" ] && [ "$(cat "$SENTINEL")" = "$TODAY" ]; then
    echo "Pipeline already ran today ($TODAY) — no catch-up needed"
    exit 0
fi

echo "Missed 9 AM run — starting full pipeline catch-up now..."
/bin/bash "$SCRIPT_DIR/run_pipeline.sh"
