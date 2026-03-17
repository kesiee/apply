#!/bin/bash
# schedule_cron.sh — Install a cron job to run main.py every morning at 7 AM
# Usage: bash schedule_cron.sh

CONDA_ENV="apply"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON=$(conda run -n "${CONDA_ENV}" which python 2>/dev/null)

if [ -z "$PYTHON" ]; then
    echo "ERROR: Could not find python in conda env '${CONDA_ENV}'. Run setup.sh first."
    exit 1
fi

LOG="$SCRIPT_DIR/logs/cron.log"
mkdir -p "$SCRIPT_DIR/logs"

# Cron line: run every day at 7:00 AM
CRON_LINE="0 7 * * * cd $SCRIPT_DIR && $PYTHON main.py --no-update >> $LOG 2>&1"

# Check if already installed
(crontab -l 2>/dev/null | grep -qF "main.py") && {
    echo "Cron job already exists. Current crontab:"
    crontab -l | grep main.py
    exit 0
}

# Install
(crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -

echo "Cron job installed:"
echo "  $CRON_LINE"
echo ""
echo "To remove: crontab -e  then delete the line"
echo "To verify: crontab -l"
